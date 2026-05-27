import asyncio
import os
from typing import List, Optional
from apify_client import ApifyClientAsync
from pydantic import BaseModel, Field, PositiveInt
import bittensor as bt

from dotenv import load_dotenv

from common.data import StrictBaseModel

load_dotenv()


class RunConfig(StrictBaseModel):
    """Configuration parameters for a single Apify Actor run."""

    api_key: str = Field(
        description="The Apify API token.",
        default=os.getenv("APIFY_API_TOKEN"),
        min_length=1,  # Can't be empty.
    )

    actor_id: str = Field(
        description="The ID of the actor to run.",
        min_length=1,  # Can't be empty.
    )

    timeout_secs: PositiveInt = Field(
        description="The timeout for the actor run.",
        default=180,
    )

    max_data_entities: PositiveInt = Field(
        description="The maximum number of items to be returned by the actor. The client will not be charged for more items than this value.",
        default=100,
    )

    debug_info: str = Field(
        description="Optional debug info to include in logs relating to this run."
    )

    memory_mb: Optional[int] = Field(
        description="The amount of memory in mb to use for this run.", default=None
    )


class ActorRunError(Exception):
    """Exception raised when an actor run fails."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(self.message)


class ActorRunner:
    def __init__(self):
        pass

    async def run(self, config: RunConfig, run_input: dict) -> List[dict]:
        """
        Run an Apify actor and return the json results.

        Args:
            config (ActorConfig): The configuration to use for running the actor.
            run_input (dict): The input parameters for the actor run.

        Raises:
            ActorRunError: If the actor run fails, raises an exception, with the run details in the exception message.

        Returns:
            list[dict]: List of items fetched from the dataset.
        """

        client = ApifyClientAsync(config.api_key)
        wait_secs = min(config.timeout_secs, 60)
        hard_timeout_secs = wait_secs + 15

        try:
            run = await asyncio.wait_for(
                client.actor(config.actor_id).call(
                    run_input=run_input,
                    max_items=config.max_data_entities,
                    timeout_secs=wait_secs,
                    # If not set, the client will wait indefinitely for the run to finish.
                    wait_secs=wait_secs,
                    memory_mbytes=config.memory_mb,
                ),
                timeout=hard_timeout_secs,
            )
        except asyncio.TimeoutError as exc:
            raise ActorRunError(
                f"Actor ({config.actor_id}) [{config.debug_info}] exceeded hard timeout "
                f"of {hard_timeout_secs}s"
            ) from exc

        # We want a success status. Timeout is also okay because it will return partial results.
        if "status" not in run or not (
            run["status"].casefold() == "SUCCEEDED".casefold()
            or run["status"].casefold() == "TIMED-OUT".casefold()
        ):
            raise ActorRunError(
                f"Actor ({config.actor_id}) [{config.debug_info}] failed: {run}"
            )

        try:
            iterator = client.dataset(run["defaultDatasetId"]).iterate_items()
            items = await asyncio.wait_for(
                _collect_items(iterator, config.max_data_entities), timeout=10
            )
        except asyncio.TimeoutError as exc:
            raise ActorRunError(
                f"Actor ({config.actor_id}) [{config.debug_info}] dataset read exceeded timeout"
            ) from exc

        bt.logging.info(
            f"Actor ({config.actor_id}) [{config.debug_info}] returned {len(items)} items "
            f"with status {run.get('status')}"
        )
        return items


async def _collect_items(iterator, max_items: int) -> List[dict]:
    items = []
    async for item in iterator:
        items.append(item)
        if len(items) >= max_items:
            break
    return items

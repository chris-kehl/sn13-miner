from fastapi import APIRouter, HTTPException, Depends
import bittensor as bt
import datetime as dt
import asyncio
import time
import sqlite3
from common.data import DataSource, TimeBucket, DataEntityBucketId, DataLabel
from common import constants
from common.protocol import GetDataEntityBucket
from common import utils
from vali_utils.api.models import (
    HealthResponse,
    LabelSize,
    AgeSize,
    LabelBytes,
    DesirabilityRequest,
)
from common.api_client import (
    ListActiveJobsRequest,
    ListActiveJobsResponse,
    SubmitJobRequest,
    SubmitOnDemandJobResponse,
    DynamicDesirabilityList,
    DynamicDesirabilityListEntry,
    OnDemandJob,
    OnDemandJobSubmission,
    ListMinerJobsForValidationRequest,
    ListMinerJobsForValidationResponse,
    MinerJobForValidation,
)
from vali_utils.api.auth.auth import require_master_key, verify_api_key
from vali_utils.api.utils import endpoint_error_handler

from dynamic_desirability.desirability_uploader import run_uploader_from_gravity
from dynamic_desirability.desirability_retrieval import get_hotkey_json_submission
from dynamic_desirability.constants import AGGREGATE_JSON_PATH, DEFAULT_JSON_PATH
from typing import List, Optional, Dict, Tuple, Any

router = APIRouter()

# Cache for expensive aggregation queries (24-hour TTL)
_label_size_cache: Dict[str, Tuple[float, List]] = {}  # source -> (timestamp, results)
_age_size_cache: Dict[str, Tuple[float, List]] = {}  # source -> (timestamp, results)
CACHE_TTL = 86400  # 24 hours in seconds


def get_validator():
    """Dependency to get validator instance"""
    if not hasattr(get_validator, "api"):
        raise HTTPException(503, "API server not initialized")
    return get_validator.api.validator


@router.get("/query_bucket/{source}")
@endpoint_error_handler
async def query_bucket(
    source: str,
    label: Optional[str] = None,
    start_bucket: Optional[int] = None,
    end_bucket: Optional[int] = None,
    validator=Depends(get_validator),
    api_key: str = Depends(verify_api_key),
):
    try:
        # Validate source
        try:
            source_id = DataSource[source.upper()].value
        except KeyError:
            raise HTTPException(400, f"Invalid source: {source}")

        bt.logging.info(f"Starting query for source: {source}, label: {label}")

        # Time handling
        now = dt.datetime.now(dt.timezone.utc)
        current_bucket = TimeBucket.from_datetime(now)

        if not end_bucket:
            end_bucket = current_bucket.id - 1
        if not start_bucket:
            start_bucket = (
                end_bucket - 24
            )  # Just look back 24 buckets instead of converting to hours

        bt.logging.info(f"Querying buckets {start_bucket} to {end_bucket}")

        # Single optimized query to get both latest bucket and miner in one go
        query = """
            WITH latest_bucket AS (
                SELECT MAX(timeBucketId) as bucket_id
                FROM MinerIndex
                WHERE source = ? 
                AND timeBucketId BETWEEN ? AND ?
                LIMIT 1
            )
            SELECT m.hotkey, m.credibility, mi.contentSizeBytes, mi.timeBucketId
            FROM MinerIndex mi
            JOIN Miner m ON mi.minerId = m.minerId
            JOIN latest_bucket lb
            WHERE mi.source = ?
            AND mi.timeBucketId = lb.bucket_id
        """
        params = [source_id, start_bucket, end_bucket, source_id]

        if label:
            query += " AND mi.labelId = ?"
            label_id = validator.evaluator.storage.label_dict.get_or_insert(
                label.strip().casefold()
            )
            params.append(label_id)

        query += " ORDER BY m.credibility DESC LIMIT 1"

        with validator.evaluator.storage.lock:
            connection = validator.evaluator.storage._create_connection()
            cursor = connection.cursor()

            bt.logging.info("Executing SQL query...")
            cursor.execute(query, params)
            result = cursor.fetchone()
            connection.close()

            if not result:
                return {
                    "status": "error",
                    "message": "No data found in specified time range",
                }

            target_hotkey, credibility, expected_size, latest_bucket = result
            bt.logging.info(f"Found miner with bucket {latest_bucket}")

            # Find miner's UID
            uid = validator.metagraph.hotkeys.index(target_hotkey)
            axon = validator.metagraph.axons[uid]

            # Create bucket request
            bucket_id = DataEntityBucketId(
                time_bucket=TimeBucket(id=latest_bucket),
                source=DataSource(source_id),
                label=DataLabel(value=label) if label else None,
            )

            # Query miner
            bt.logging.info(f"Querying miner {uid} for bucket {latest_bucket}")
            async with bt.dendrite(wallet=validator.wallet) as dendrite:
                response = await dendrite.forward(
                    axons=[axon],
                    synapse=GetDataEntityBucket(
                        data_entity_bucket_id=bucket_id,
                        version=constants.PROTOCOL_VERSION,
                    ),
                    timeout=30,
                )

            if not response:
                return {"status": "error", "message": "No response from miner"}

            data = []
            for entity in response[0].data_entities:
                data.append(
                    {
                        "uri": entity.uri,
                        "datetime": entity.datetime.isoformat(),
                        "source": DataSource(entity.source).name,
                        "label": entity.label.value if entity.label else None,
                        "content": entity.content.decode("utf-8"),
                    }
                )

            return {
                "status": "success",
                "miner": {"hotkey": target_hotkey, "uid": uid},
                "bucket": {
                    "id": latest_bucket,
                    "start": TimeBucket.to_date_range(
                        TimeBucket(id=latest_bucket)
                    ).start.isoformat(),
                    "end": TimeBucket.to_date_range(
                        TimeBucket(id=latest_bucket)
                    ).end.isoformat(),
                    "source": source.upper(),
                    "label": label,
                    "expected_size": expected_size,
                },
                "data": data,
            }

    except Exception as e:
        bt.logging.error(f"Error querying bucket: {str(e)}")
        raise HTTPException(500, str(e))


@router.get("/health", response_model=HealthResponse)
@endpoint_error_handler
async def health_check(
    validator=Depends(get_validator), api_key: str = Depends(verify_api_key)
):
    """Health check endpoint"""
    miner_uids = utils.get_miner_uids(
        validator.metagraph, validator.config.vpermit_rao_limit
    )
    return {
        "status": "healthy" if validator.is_healthy() else "unhealthy",
        "timestamp": dt.datetime.utcnow(),
        "miners_available": len(miner_uids),
        "netuid": validator.config.netuid,
        "hotkey": validator.wallet.hotkey.ss58_address,
        "version": "1.0.0",
    }


def _fetch_label_sizes_sync(source_id: int, storage) -> List[Tuple]:
    """Synchronous read-only DB query - runs without holding the main lock.

    Uses a separate connection with read-only intent. SQLite shared cache
    allows concurrent readers, so this won't block validator writes.
    The 120s timeout on connection handles any brief lock contention.
    """

    connection = storage._create_connection()
    try:
        cursor = connection.cursor()
        # Set a shorter busy timeout for this read-only query
        cursor.execute("PRAGMA busy_timeout = 5000")  # 5 seconds max wait
        cursor.execute(
            """
            SELECT
                labelId,
                SUM(contentSizeBytes) as contentSizeBytes,
                SUM(contentSizeBytes * credibility) as adjContentSizeBytes
            FROM MinerIndex
            JOIN Miner USING (minerId)
            WHERE source = ?
            GROUP BY labelId
            ORDER BY adjContentSizeBytes DESC
            LIMIT 1000
        """,
            [source_id],
        )
        results = cursor.fetchall()
    except sqlite3.OperationalError as e:
        bt.logging.warning(f"DB contention in get_top_labels_by_source: {e}")
        raise
    finally:
        connection.close()
    return results


@router.get("/get_top_labels_by_source/{source}", response_model=List[LabelSize])
@endpoint_error_handler
async def get_label_sizes(
    source: str,
    validator=Depends(get_validator),
    api_key: str = Depends(verify_api_key),
):
    """Get content size information by label for a specific source"""
    try:
        # Validate source
        try:
            source_id = DataSource[source.upper()].value
        except KeyError:
            raise HTTPException(400, f"Invalid source: {source}")

        cache_key = source.upper()
        now = time.time()

        # Check cache first
        if cache_key in _label_size_cache:
            cached_time, cached_results = _label_size_cache[cache_key]
            if now - cached_time < CACHE_TTL:
                bt.logging.debug(f"Cache hit for get_top_labels_by_source/{source}")
                return cached_results

        # Cache miss - run expensive query in thread pool to not block event loop
        bt.logging.info(
            f"Cache miss for get_top_labels_by_source/{source}, running query..."
        )
        loop = asyncio.get_event_loop()
        raw_results = await loop.run_in_executor(
            None, _fetch_label_sizes_sync, source_id, validator.evaluator.storage
        )

        # Translate labelIds to label values (fast, no lock needed)
        labels = [
            LabelSize(
                label_value=validator.evaluator.storage.label_dict.get_by_id(row[0]),
                content_size_bytes=int(row[1]),
                adj_content_size_bytes=int(row[2]),
            )
            for row in raw_results
        ]

        # Update cache
        _label_size_cache[cache_key] = (now, labels)
        bt.logging.info(f"Cached {len(labels)} labels for source {source}")

        return labels

    except Exception as e:
        bt.logging.error(f"Error getting label sizes: {str(e)}")
        raise HTTPException(500, str(e))


def _fetch_age_sizes_sync(source_id: int, storage) -> List[Tuple]:
    """Synchronous read-only DB query - runs without holding the main lock."""
    connection = storage._create_connection()
    try:
        cursor = connection.cursor()
        cursor.execute("PRAGMA busy_timeout = 5000")
        cursor.execute(
            """
            SELECT
                timeBucketId,
                SUM(contentSizeBytes) as contentSizeBytes,
                SUM(contentSizeBytes * credibility) as adjContentSizeBytes
            FROM Miner
            JOIN MinerIndex USING (minerId)
            WHERE source = ?
            GROUP BY timeBucketId
            ORDER BY timeBucketId DESC
            LIMIT 1000
        """,
            [source_id],
        )
        results = cursor.fetchall()
    except sqlite3.OperationalError as e:
        bt.logging.warning(f"DB contention in get_age_sizes: {e}")
        raise
    finally:
        connection.close()
    return results


@router.get("/ages", response_model=List[AgeSize])
@endpoint_error_handler
async def get_age_sizes(
    source: str,
    validator=Depends(get_validator),
    api_key: str = Depends(verify_api_key),
):
    """Get content size information by age bucket for a specific source from Miner and MinerIndex validator tables"""
    try:
        # Validate source
        try:
            source_id = DataSource[source.upper()].value
        except KeyError:
            raise HTTPException(400, f"Invalid source: {source}")

        cache_key = source.upper()
        now = time.time()

        # Check cache first
        if cache_key in _age_size_cache:
            cached_time, cached_results = _age_size_cache[cache_key]
            if now - cached_time < CACHE_TTL:
                bt.logging.debug(f"Cache hit for ages/{source}")
                return cached_results

        # Cache miss - run expensive query in thread pool
        bt.logging.info(f"Cache miss for ages/{source}, running query...")
        loop = asyncio.get_event_loop()
        raw_results = await loop.run_in_executor(
            None, _fetch_age_sizes_sync, source_id, validator.evaluator.storage
        )

        ages = [
            AgeSize(
                time_bucket_id=row[0],
                content_size_bytes=int(row[1]),
                adj_content_size_bytes=int(row[2]),
            )
            for row in raw_results
        ]

        # Update cache
        _age_size_cache[cache_key] = (now, ages)
        bt.logging.info(f"Cached {len(ages)} age buckets for source {source}")

        return ages

    except Exception as e:
        bt.logging.error(f"Error getting age sizes: {str(e)}")
        raise HTTPException(500, f"Error retrieving age sizes: {str(e)}")


@router.post("/set_desirabilities")
@endpoint_error_handler
async def set_desirabilities(
    request: DesirabilityRequest,
    validator=Depends(get_validator),
    api_key: str = Depends(require_master_key),
):
    try:
        success, message = run_uploader_from_gravity(
            validator.config, request.desirabilities
        )
        if not success:
            bt.logging.error(f"Could not set desirabilities error message\n: {message}")
            raise HTTPException(status_code=400, detail=message)
        return {"status": "success", "message": message}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        bt.logging.error(f"Error setting desirabilities: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/get_desirabilities")
@endpoint_error_handler
async def get_desirability_list(
    hotkey: str = None,
    validator=Depends(get_validator),
    api_key: str = Depends(verify_api_key),
):
    """If hotkey specified, return the current unscaled json submission for a specific validator hotkey.
    Otherwise, return the current aggregate desirability list."""
    try:
        subtensor = validator.subtensor
        netuid = validator.evaluator.config.netuid
        metagraph = validator.evaluator.metagraph
        return get_hotkey_json_submission(
            subtensor=subtensor, netuid=netuid, metagraph=metagraph, hotkey=hotkey
        )
    except Exception as e:
        bt.logging.error(f"Error getting desirabilities: {str(e)}")
        raise HTTPException(500, f"Error retrieving desirabilities: {str(e)}")


@router.get("/get_bytes_by_label", response_model=LabelBytes)
@endpoint_error_handler
async def get_bytes_by_label(
    label: str, validator=Depends(get_validator), api_key: str = Depends(verify_api_key)
):
    """
    Returns the total sum of contentSizeBytes and adjusted bytes for the given label.
    """
    try:
        # Normalize label as done in the storage system
        normalized_label = label.strip().casefold()
        if not normalized_label:
            return LabelBytes(label=label, total_bytes=0, adj_total_bytes=0.0)

        with validator.evaluator.storage.lock:
            connection = validator.evaluator.storage._create_connection()
            cursor = connection.cursor()

            # Get label ID from label dictionary
            label_id = validator.evaluator.storage.label_dict.get_or_insert(
                normalized_label
            )

            # Query both raw bytes and adjusted bytes (weighted by credibility)
            cursor.execute(
                """
                SELECT 
                    SUM(contentSizeBytes) as total_bytes,
                    SUM(contentSizeBytes * credibility) as adj_total_bytes
                FROM MinerIndex
                JOIN Miner USING (minerId)
                WHERE labelId = ?
            """,
                [label_id],
            )

            row = cursor.fetchone()
            total_bytes = row[0] if row and row[0] is not None else 0
            adj_total_bytes = row[1] if row and row[1] is not None else 0.0

            connection.close()

            return LabelBytes(
                label=label,
                total_bytes=int(total_bytes),
                adj_total_bytes=int(adj_total_bytes),
            )

    except Exception as e:
        bt.logging.error(f"Error getting bytes for label {label}: {str(e)}")
        raise HTTPException(500, f"Error retrieving bytes for label: {str(e)}")


@router.get("/monitoring/system-status")
@endpoint_error_handler
async def system_health_check(_: bool = Depends(require_master_key)):
    """Internal health check endpoint for monitoring"""
    return {"status": "healthy", "timestamp": dt.datetime.utcnow().isoformat()}


# =============================================================================
# On-Demand Job Routes
# =============================================================================

# In-memory storage for on-demand jobs and submissions (in production, this should be in a database)
_on_demand_jobs: Dict[str, OnDemandJob] = {}
_on_demand_submissions: Dict[str, OnDemandJobSubmission] = {}


@router.post("/on-demand/miner/jobs/active", response_model=ListActiveJobsResponse)
@endpoint_error_handler
async def list_active_jobs(
    request: ListActiveJobsRequest,
    validator=Depends(get_validator),
    api_key: str = Depends(verify_api_key),
):
    """
    POST /on-demand/miner/jobs/active
    Returns a list of active on-demand jobs for miners to process.
    """
    try:
        # Filter jobs that are not expired and not yet submitted
        active_jobs = []
        now = dt.datetime.now(dt.timezone.utc)
        
        for job_id, job in _on_demand_jobs.items():
            if job.expire_at and job.expire_at > now:
                # Check if job was created after the 'since' timestamp
                if job.created_at and job.created_at >= request.since:
                    active_jobs.append(job)
        
        bt.logging.info(f"Returning {len(active_jobs)} active on-demand jobs")
        return ListActiveJobsResponse(jobs=active_jobs)
    except Exception as e:
        bt.logging.error(f"Error listing active jobs: {str(e)}")
        raise HTTPException(500, f"Error listing active jobs: {str(e)}")


@router.post("/on-demand/miner/jobs/submit", response_model=SubmitOnDemandJobResponse)
@endpoint_error_handler
async def submit_job(
    request: SubmitJobRequest,
    validator=Depends(get_validator),
    api_key: str = Depends(verify_api_key),
):
    """
    POST /on-demand/miner/jobs/submit
    Submit results for an on-demand job.
    """
    try:
        submission = request.submission
        
        # Store the submission
        _on_demand_submissions[submission.job_id] = submission
        
        bt.logging.info(f"Received submission for job {submission.job_id} from miner {submission.miner_hotkey}")
        
        # Return presigned upload URL (in production, this would be generated by S3)
        # For now, return a placeholder
        return SubmitOnDemandJobResponse(
            presigned_post_upload_data={
                "url": f"/api/v1/on-demand/jobs/{submission.job_id}/upload",
                "fields": {},
            }
        )
    except Exception as e:
        bt.logging.error(f"Error submitting job: {str(e)}")
        raise HTTPException(500, f"Error submitting job: {str(e)}")


@router.get("/dynamic-desirability/miner/get-latest-list", response_model=DynamicDesirabilityList)
@endpoint_error_handler
async def get_latest_dd_list_miner(
    validator=Depends(get_validator),
    api_key: str = Depends(verify_api_key),
):
    """
    GET /dynamic-desirability/miner/get-latest-list
    Returns the latest Dynamic Desirability list for miners.
    """
    try:
        # Load from the aggregate JSON file
        import json
        import os
        
        script_dir = os.path.dirname(os.path.abspath(__file__))
        # Go up to the dynamic_desirability folder
        dd_dir = os.path.join(os.path.dirname(script_dir), "..", "dynamic_desirability")
        total_path = os.path.join(dd_dir, AGGREGATE_JSON_PATH)
        default_path = os.path.join(dd_dir, DEFAULT_JSON_PATH)
        
        # Try to load aggregate, fall back to default
        if os.path.exists(total_path):
            with open(total_path, 'r') as f:
                jobs = json.load(f)
        else:
            bt.logging.warning(f"Aggregate DD list not found at {total_path}, using default")
            with open(default_path, 'r') as f:
                jobs = json.load(f)
        
        # Convert jobs to DynamicDesirabilityList format
        entries = []
        for job in jobs:
            entry = DynamicDesirabilityListEntry(
                id=job.get("id", ""),
                platform=job["params"].get("platform", ""),
                weight=job.get("weight", 1.0),
                label=job["params"].get("label"),
                keyword=job["params"].get("keyword"),
                post_start_datetime=job["params"].get("post_start_datetime"),
                post_end_datetime=job["params"].get("post_end_datetime"),
                max_rows=job.get("max_rows"),
            )
            entries.append(entry)
        
        return DynamicDesirabilityList(
            version="1.0.0",
            generated_at=dt.datetime.now(dt.timezone.utc),
            entries=entries,
        )
    except Exception as e:
        bt.logging.error(f"Error getting DD list: {str(e)}")
        raise HTTPException(500, f"Error getting DD list: {str(e)}")


@router.get("/dynamic-desirability/validator/get-latest-list", response_model=DynamicDesirabilityList)
@endpoint_error_handler
async def get_latest_dd_list_validator(
    validator=Depends(get_validator),
    api_key: str = Depends(verify_api_key),
):
    """
    GET /dynamic-desirability/validator/get-latest-list
    Returns the latest Dynamic Desirability list for validators.
    """
    # Same implementation as miner endpoint
    return await get_latest_dd_list_miner(validator, api_key)


@router.post("/on-demand/validator/jobs", response_model=ListMinerJobsForValidationResponse)
@endpoint_error_handler
async def list_miner_jobs_for_validation(
    request: ListMinerJobsForValidationRequest,
    validator=Depends(get_validator),
    api_key: str = Depends(verify_api_key),
):
    """
    POST /on-demand/validator/jobs
    Returns a list of on-demand jobs with submissions for a specific miner.
    Used by validators to evaluate miner submissions.
    """
    try:
        # Filter submissions for the specified miner
        miner_submissions = []
        for job_id, submission in _on_demand_submissions.items():
            if submission.miner_hotkey == request.miner_hotkey:
                # Check if submission is within the time window
                if submission.submitted_at and request.expired_since <= submission.submitted_at <= request.expired_until:
                    # Get the corresponding job
                    job = _on_demand_jobs.get(job_id)
                    if job:
                        miner_submissions.append(MinerJobForValidation(
                            job=job,
                            submission=submission
                        ))
        
        # Limit results
        miner_submissions = miner_submissions[:request.limit]
        
        bt.logging.info(f"Returning {len(miner_submissions)} jobs for miner {request.miner_hotkey}")
        return ListMinerJobsForValidationResponse(jobs=miner_submissions)
    except Exception as e:
        bt.logging.error(f"Error listing miner jobs: {str(e)}")
        raise HTTPException(500, f"Error listing miner jobs: {str(e)}")

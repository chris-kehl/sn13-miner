
import sys, pytest, collections, collections.abc, urllib3.exceptions, _pytest.pytester, numpy;
collections.Mapping = collections.abc.Mapping;
collections.MutableMapping = collections.abc.MutableMapping;
collections.MutableSet = collections.abc.MutableSet;
collections.Sequence = collections.abc.Sequence;
collections.Callable = collections.abc.Callable;
collections.Iterable = collections.abc.Iterable;
collections.Iterator = collections.abc.Iterator;
urllib3.exceptions.SNIMissingWarning = urllib3.exceptions.DependencyWarning;
pytest.RemovedInPytest4Warning = DeprecationWarning;
_pytest.pytester.Testdir = _pytest.pytester.Pytester;
numpy.PINF = numpy.inf;
numpy.unicode_ = numpy.str_;
numpy.bytes_ = numpy.bytes_;
numpy.float_ = numpy.float64;
numpy.string_ = numpy.bytes_;
numpy.NaN = numpy.nan;


print("""
╔══════════════════════════════════════════════════════════════════════════════╗
║                    REDDIT-ONLY MODE SETUP COMPLETE                           ║
╠══════════════════════════════════════════════════════════════════════════════╣
║                                                                              ║
║  The miner has been configured for Reddit-only mode without Apify.           ║
║                                                                              ║
║  CHANGES MADE:                                                               ║
║  ─────────────                                                               ║
║  1. Removed Apify budget checking code from apidojo_scraper.py               ║
║  2. Verified scraping_config.json has only Reddit.json scraper               ║
║  3. Updated .env.example for Reddit-only mode documentation                  ║
║  4. Updated README.md to reflect Reddit-only configuration                   ║
║                                                                              ║
║  EXISTING FEATURES (from previous PR):                                       ║
║  ─────────────────────────────────────                                       ║
║  ✓ User-Agent rotation in reddit_json_scraper.py                             ║
║  ✓ Tor proxy support for Reddit scraping                                     ║
║  ✓ Exponential backoff retry logic for 403/429 errors                        ║
║  ✓ On-demand API endpoints implemented                                       ║
║  ✓ PR #842 validation improvements                                           ║
║                                                                              ║
║  TO RUN THE MINER:                                                           ║
║  ─────────────────                                                             ║
║  1. Configure environment:                                                   ║
║     cp .env.example .env                                                     ║
║     nano .env  # Edit with your settings                                     ║
║                                                                              ║
║  2. (Optional) Enable Tor for better privacy:                                ║
║     sudo apt-get install tor                                                 ║
║     sudo systemctl start tor                                                 ║
║     # Set TOR_ENABLED=true in .env                                           ║
║                                                                              ║
║  3. Run the miner:                                                           ║
║     export $(cat .env | xargs)                                               ║
║     python ./neurons/miner.py --wallet.name your-wallet \\\n║       --wallet.hotkey your-hotkey --netuid 13                                ║
║                                                                              ║
║  NOTE: Reddit-only mode will result in reduced emissions compared to         ║
║  full mode with X/Twitter scraping.                                          ║
║                                                                              ║
╚══════════════════════════════════════════════════════════════════════════════╝
""")
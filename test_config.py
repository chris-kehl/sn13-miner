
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


import json

# Verify scraping_config.json has only Reddit.json
with open('scraping/config/scraping_config.json', 'r') as f:
    config = json.load(f)

print('Scraping Configuration:')
for sc in config.get('scraper_configs', []):
    print(f'  - {sc["scraper_id"]}: cadence={sc["cadence_seconds"]}s')
    
# Check it's Reddit-only
scrapers = [sc['scraper_id'] for sc in config.get('scraper_configs', [])]
if 'X.apidojo' in scrapers:
    print('\n⚠️ WARNING: X.apidojo scraper is still in config!')
else:
    print('\n✓ Reddit-only mode: No X.apidojo scraper found')

# Check for Reddit.json
if 'Reddit.json' in scrapers:
    print('✓ Reddit.json scraper is configured')
else:
    print('✗ Reddit.json scraper is NOT in config!')
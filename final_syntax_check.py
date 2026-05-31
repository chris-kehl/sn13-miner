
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


import ast
import sys

# Check all modified files
files = [
    'scraping/x/apidojo_scraper.py',
    'scraping/reddit/reddit_json_scraper.py',
    'scraping/reddit/reddit_custom_scraper.py',
    'vali_utils/api/routes.py',
    'scraping/config/scraping_config.json',
    '.env.example',
    'README.md',
]

print("=== Final Syntax Check ===\n")

for filepath in files:
    if filepath.endswith('.py'):
        try:
            with open(filepath, 'r') as f:
                source = f.read()
            ast.parse(source)
            print(f"✓ {filepath}")
        except SyntaxError as e:
            print(f"✗ {filepath}: {e}")
            sys.exit(1)
    elif filepath.endswith('.json'):
        try:
            import json
            with open(filepath, 'r') as f:
                json.load(f)
            print(f"✓ {filepath}")
        except json.JSONDecodeError as e:
            print(f"✗ {filepath}: {e}")
            sys.exit(1)
    else:
        print(f"✓ {filepath} (not checked)")

print("\n=== All Files Valid ===")
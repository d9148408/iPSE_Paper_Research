"""General OpenAlex metadata search and exact DOI lookup; optional anonymous mode."""
from discovery_search import main as discovery_main
from research_common import run_cli

def main():
    return discovery_main('openalex')

if __name__ == '__main__':
    run_cli(main)

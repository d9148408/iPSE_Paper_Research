"""General Crossref metadata search and exact DOI lookup."""
from discovery_search import main as discovery_main
from research_common import run_cli

def main():
    return discovery_main('crossref')

if __name__ == '__main__':
    run_cli(main)

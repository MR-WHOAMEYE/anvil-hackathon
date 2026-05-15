"""
NEXUS Research Tools — Tavily Search + Firecrawl Deep Scraping

Implements the two-stage research pipeline:
1. Tavily: Semantic search returning top-5 relevant URLs
2. Firecrawl: Deep scrape top-3 URLs into clean markdown for LLM consumption
"""

from typing import List, Dict, Any, Optional

from nexus.config import settings
from nexus.tracing.structured_logger import get_logger

logger = get_logger("ResearchTools")


class ResearchTools:
    """
    Web research pipeline for the NEXUS Investigator Agent.

    Combines Tavily semantic search with Firecrawl deep scraping to
    produce comprehensive research findings for root cause analysis.
    """

    def __init__(self):
        self._tavily_client = None
        self._firecrawl_client = None
        self._tavily_available = False
        self._firecrawl_available = False

    def _ensure_tavily(self):
        """Lazily initialize Tavily client."""
        if self._tavily_client is not None:
            return
        try:
            if settings.TAVILY_API_KEY:
                from tavily import TavilyClient
                self._tavily_client = TavilyClient(api_key=settings.TAVILY_API_KEY)
                self._tavily_available = True
                logger.info("tavily_initialized")
            else:
                logger.warning("tavily_skipped", reason="no_api_key")
        except ImportError:
            logger.warning("tavily_skipped", reason="library_not_installed")
        except Exception as e:
            logger.error("tavily_init_failed", error=str(e))

    def _ensure_firecrawl(self):
        """Lazily initialize Firecrawl client."""
        if self._firecrawl_client is not None:
            return
        try:
            if settings.FIRECRAWL_API_KEY:
                from firecrawl import FirecrawlApp
                self._firecrawl_client = FirecrawlApp(api_key=settings.FIRECRAWL_API_KEY)
                self._firecrawl_available = True
                logger.info("firecrawl_initialized")
            else:
                logger.warning("firecrawl_skipped", reason="no_api_key")
        except ImportError:
            logger.warning("firecrawl_skipped", reason="library_not_installed")
        except Exception as e:
            logger.error("firecrawl_init_failed", error=str(e))

    async def tavily_search(
        self,
        error_class: str,
        library_name: str = "",
        version: str = "",
        max_results: int = 5
    ) -> List[Dict[str, Any]]:
        """
        Perform a semantic web search using Tavily.

        Constructs a targeted query for the error class and library,
        focusing on GitHub and StackOverflow results.

        Args:
            error_class: The error type or exception name
            library_name: Related library or framework
            version: Library version if known
            max_results: Maximum number of results (default: 5)

        Returns:
            List of dicts with url, title, and content keys
        """
        self._ensure_tavily()

        if not self._tavily_available:
            logger.warning("tavily_unavailable", action="search_skipped")
            return []

        try:
            query = f"{error_class} {library_name} {version} fix site:github.com OR stackoverflow.com"
            query = query.strip()

            response = self._tavily_client.search(
                query=query,
                max_results=max_results,
                search_depth="advanced"
            )

            results = []
            for item in response.get("results", []):
                results.append({
                    "url": item.get("url", ""),
                    "title": item.get("title", ""),
                    "content": item.get("content", ""),
                    "score": item.get("score", 0.0)
                })

            logger.info(
                "tavily_search_complete",
                query=query[:100],
                results_count=len(results)
            )
            return results

        except Exception as e:
            logger.error("tavily_search_failed", error=str(e))
            return []

    async def firecrawl_scrape(self, url: str) -> Optional[str]:
        """
        Deep-scrape a URL and return clean markdown content.

        Uses Firecrawl to extract the full page content and convert
        it to clean markdown suitable for LLM ingestion.

        Args:
            url: URL to scrape

        Returns:
            Clean markdown content string, or None if failed
        """
        self._ensure_firecrawl()

        if not self._firecrawl_available:
            logger.warning("firecrawl_unavailable", action="scrape_skipped")
            return None

        try:
            result = self._firecrawl_client.scrape_url(
                url,
                params={"formats": ["markdown"]}
            )

            content = result.get("markdown", "") if isinstance(result, dict) else ""

            if content:
                # Truncate very long content to keep within LLM context
                if len(content) > 8000:
                    content = content[:8000] + "\n\n[... content truncated for context window ...]"

                logger.info(
                    "firecrawl_scrape_complete",
                    url=url[:100],
                    content_length=len(content)
                )
            return content

        except Exception as e:
            logger.error("firecrawl_scrape_failed", url=url[:100], error=str(e))
            return None

    async def research_pipeline(
        self,
        error_class: str,
        library_name: str = "",
        version: str = "",
        scrape_top_n: int = 3
    ) -> Dict[str, Any]:
        """
        Full research pipeline: Tavily search → Firecrawl scrape top URLs.

        Args:
            error_class: Error type or exception name
            library_name: Related library or framework
            version: Library version if known
            scrape_top_n: Number of top URLs to deep-scrape (default: 3)

        Returns:
            Dict with:
                - research_findings: Concatenated markdown from scraping
                - research_sources: List of scraped URLs
                - search_results: Raw Tavily search results
        """
        # Stage 1: Tavily search
        search_results = await self.tavily_search(
            error_class=error_class,
            library_name=library_name,
            version=version
        )

        # Stage 2: Firecrawl scrape top results
        research_findings_parts = []
        research_sources = []

        for result in search_results[:scrape_top_n]:
            url = result.get("url", "")
            if not url:
                continue

            scraped_content = await self.firecrawl_scrape(url)
            if scraped_content:
                research_findings_parts.append(
                    f"### Source: {result.get('title', url)}\nURL: {url}\n\n{scraped_content}"
                )
                research_sources.append(url)

        # Fallback: use Tavily snippets if Firecrawl unavailable
        if not research_findings_parts and search_results:
            for result in search_results:
                content = result.get("content", "")
                if content:
                    research_findings_parts.append(
                        f"### {result.get('title', 'Search Result')}\nURL: {result.get('url', '')}\n\n{content}"
                    )
                    research_sources.append(result.get("url", ""))

        research_findings = "\n\n---\n\n".join(research_findings_parts)

        logger.info(
            "research_pipeline_complete",
            search_results=len(search_results),
            sources_scraped=len(research_sources),
            total_content_length=len(research_findings)
        )

        return {
            "research_findings": research_findings,
            "research_sources": research_sources,
            "search_results": search_results
        }

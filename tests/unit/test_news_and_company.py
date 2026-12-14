import uuid
from datetime import UTC, datetime

from app.core.control import MemoryControlPlane, RateLimit
from app.core.database import build_engine, build_session_factory, init_db
from app.models.company import Company, Listing
from app.models.news import NewsAnalysis
from app.providers.base import Capability, NewsItemDTO, ProviderAdapter, Region
from app.providers.llm.openrouter import LlmResult, LlmUsage
from app.providers.registry import ProviderRegistry
from app.repositories.company import CompanyRepository
from app.repositories.news import NewsRepository
from app.services.news_service import (
    ArticleClassification,
    BatchClassification,
    NewsService,
)


class _StubNewsProvider(ProviderAdapter):
    name = "stub_provider_" + "x" * 30
    capabilities = frozenset({Capability.NEWS})
    regions = frozenset({Region.GLOBAL})
    rate_limit = RateLimit(per_minute=100)

    async def news(self, query: str, company_name: str,
                   lookback_days: int) -> list[NewsItemDTO]:
        return [
            NewsItemDTO(
                url="https://example.com/" + ("a" * 1200),
                headline="Test headline",
                summary="Summary",
                outlet="Outlet " + ("b" * 250),
                published_at=datetime.now(UTC),
                language="english_long",
            )
        ]


class _StubLongModelLlm:
    async def structured(self, schema, system: str, user: str, model: str | None = None):
        out = BatchClassification(articles=[
            ArticleClassification(
                index=0,
                sentiment="positive",
                sentiment_score=0.6,
                confidence=0.8,
                importance=0.7,
                category="very_long_category_name_" + ("c" * 30),
                expected_impact="Positive revenue momentum.",
                affected_segments=["Cloud"],
            )
        ])
        return LlmResult(
            out,
            LlmUsage(model="nvidia/nemotron-3-ultra-550b-a55b:free",
                     tokens_in=10, tokens_out=20),
            "{}",
        )


async def test_news_refresh_clamps_postgres_bounded_columns(tmp_path):
    engine = build_engine(f"sqlite+aiosqlite:///{tmp_path / 'news.db'}")
    await init_db(engine)
    factory = build_session_factory(engine)
    try:
        async with factory() as session:
            c = Company(name="Acme Corp", country="US")
            session.add(c)
            await session.flush()
            session.add(Listing(
                company_id=c.id, ticker="ACME", exchange="NASDAQ", is_primary=True,
            ))
            await session.commit()
            cid: uuid.UUID = c.id

        registry = ProviderRegistry(
            [_StubNewsProvider(None)],  # type: ignore[arg-type]
            MemoryControlPlane(),
            chains={Capability.NEWS: [_StubNewsProvider.name]},
        )
        async with factory() as session:
            svc = NewsService(
                CompanyRepository(session),
                NewsRepository(session),
                registry,
                _StubLongModelLlm(),  # type: ignore[arg-type]
                "test-model",
            )
            res = await svc.refresh(cid, lookback_days=7)
            await session.commit()
            assert res["new"] == 1
            assert res["classified"] == 1

        async with factory() as session:
            articles = await NewsRepository(session).recent(cid)
            assert len(articles) == 1
            art = articles[0]
            assert len(art.url) == 1000
            assert art.outlet is not None and len(art.outlet) == 200
            assert art.language is not None and len(art.language) == 8
            assert len(art.provider) == 32
            analysis = await session.get(NewsAnalysis, art.id)
            assert analysis is not None
            assert len(analysis.method) == 32
            assert analysis.category is not None and len(analysis.category) == 32
    finally:
        await engine.dispose()


async def test_create_with_listing_handles_existing_listing(tmp_path):
    engine = build_engine(f"sqlite+aiosqlite:///{tmp_path / 'comp.db'}")
    await init_db(engine)
    factory = build_session_factory(engine)
    try:
        async with factory() as session:
            repo = CompanyRepository(session)
            first = await repo.create_with_listing(
                name="Tesla, Inc.", country="US", ticker="TSLA",
                exchange="NASDAQ", yahoo_symbol="TSLA", currency="USD",
            )
            second = await repo.create_with_listing(
                name="Tesla, Inc.", country="US", ticker="TSLA",
                exchange="NASDAQ", yahoo_symbol="TSLA", currency="USD",
            )
            await session.commit()
            assert first.id == second.id
    finally:
        await engine.dispose()

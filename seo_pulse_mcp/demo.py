"""Public preview of the bundled sample, independent of the hosted caller and Google."""
from functools import cache

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, PlainTextResponse

from .checkup import QUESTIONS, build_checkup
from .connectors.fixture import FixtureGA4Connector, FixtureGSCConnector
from .messages import sample_language
from .settings import load_settings


@cache
def sample_report(question):
    return build_checkup(question, FixtureGSCConnector(), FixtureGA4Connector(), load_settings({}))


def sample_answers(language):
    """Replay a full and a partial week, even if the live connector is configured."""
    token = sample_language.set(language)
    try:
        return [
            build_checkup("search", FixtureGSCConnector(), FixtureGA4Connector(), load_settings({}),
                          end_date=end)["answer"]
            for end in ("2026-10-11", "2026-10-12")
        ]
    finally:
        sample_language.reset(token)


async def demo_download(request):
    question = request.query_params.get("question", "traffic")
    if question not in QUESTIONS:
        return PlainTextResponse("查無此健檢項目。", status_code=404)
    report = await run_in_threadpool(sample_report, question)
    return JSONResponse(report, headers={"Cache-Control": "public, max-age=300",
                        "Content-Disposition": f'attachment; filename="seo-pulse-{question}-sample.json"'})

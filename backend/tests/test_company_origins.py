from backend.company_origins import (
    VEEWASH_WEB_ORIGIN,
    WASHPRO_WEB_ORIGIN,
    company_absolute_url,
    origin_for_company,
)


def test_cutover_off_keeps_both_companies_on_the_shared_origin(monkeypatch):
    monkeypatch.delenv("WASHPRO_ORIGIN_CUTOVER", raising=False)
    monkeypatch.setenv("PUBLIC_APP_URL", VEEWASH_WEB_ORIGIN)
    assert origin_for_company(slug="veewash") == VEEWASH_WEB_ORIGIN
    assert origin_for_company(organization_id=1) == VEEWASH_WEB_ORIGIN
    assert company_absolute_url("/pin/washpro", slug="washpro") == f"{VEEWASH_WEB_ORIGIN}/pin/washpro"
    assert company_absolute_url("/pin/veewash", organization_id=3) == f"{VEEWASH_WEB_ORIGIN}/pin/veewash"


def test_cutover_moves_only_washpro(monkeypatch):
    monkeypatch.setenv("WASHPRO_ORIGIN_CUTOVER", "true")
    monkeypatch.setenv("PUBLIC_APP_URL", VEEWASH_WEB_ORIGIN)
    assert company_absolute_url("/pin/washpro", organization_id=1) == f"{WASHPRO_WEB_ORIGIN}/pin/washpro"
    assert company_absolute_url("/pin/veewash?next=/pin-issues", slug="veewash") == (
        f"{VEEWASH_WEB_ORIGIN}/pin/veewash?next=/pin-issues"
    )
    assert company_absolute_url("//evil", slug="washpro") is None


def test_missing_shared_origin_stays_empty_until_cutover(monkeypatch):
    monkeypatch.delenv("WASHPRO_ORIGIN_CUTOVER", raising=False)
    for key in ("PUBLIC_APP_URL", "FRONTEND_URL", "CORS_ALLOWED_ORIGINS", "CORS_ORIGINS"):
        monkeypatch.delenv(key, raising=False)
    assert origin_for_company(slug="washpro") == ""
    assert company_absolute_url("/clock", organization_id=1) is None
    monkeypatch.setenv("WASHPRO_ORIGIN_CUTOVER", "1")
    assert origin_for_company(slug="washpro") == WASHPRO_WEB_ORIGIN

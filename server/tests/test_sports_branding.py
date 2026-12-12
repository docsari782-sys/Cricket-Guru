import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import sports_branding as branding


class _Response:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class _AsyncClient:
    def __init__(self, responses, **kwargs):
        self.responses = list(responses)
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def get(self, url, params=None):
        self.calls.append((url, params or {}))
        if self.responses:
            return self.responses.pop(0)
        return _Response({"query": {"search": []}})


class SportsBrandingTests(unittest.TestCase):
    def test_normalises_entity_names(self):
        self.assertEqual(branding._normalise_entity_text("FC Barcelona"), "fc barcelona")

    def test_requires_sport_team_identity_not_country_only(self):
        self.assertTrue(branding._has_relevant_team_description(
            "Bangladesh national cricket team", "Cricket"))
        self.assertTrue(branding._has_relevant_team_description(
            "professional association football club", "Football"))
        self.assertFalse(branding._has_relevant_team_description(
            "sovereign country in South Asia", "Cricket"))
        self.assertFalse(branding._has_relevant_team_description(
            "professional association football club", "Cricket"))
        self.assertFalse(branding._has_relevant_team_description(
            "national cricket team", "Football"))

    def _asset_responses(self, license_metadata):
        return [
            _Response({"search": [{
                "id": "Q123", "label": "Bangladesh national cricket team",
                "description": "Bangladesh national cricket team"
            }]}),
            _Response({"entities": {"Q123": {"descriptions": {
                "en": {"value": "Bangladesh national cricket team"}
            }, "claims": {"P154": [{
                "mainsnak": {"datavalue": {"value": "Bangladesh cricket team logo.svg"}}
            }]}}}}),
            _Response({"query": {"pages": {"1": {
                "title": "File:Bangladesh cricket team logo.svg",
                "canonicalurl": "https://commons.wikimedia.org/wiki/File:Bangladesh_cricket_team_logo.svg",
                "imageinfo": [{
                    "thumburl": "https://upload.wikimedia.org/wikipedia/commons/thumb/example.png",
                    "extmetadata": license_metadata
                }]
            }}}})
        ]

    def test_accepts_commons_logo_and_preserves_license_metadata(self):
        metadata = {
            "LicenseShortName": {"value": "CC BY-SA 4.0"},
            "LicenseUrl": {"value": "https://creativecommons.org/licenses/by-sa/4.0/"},
            "Artist": {"value": "Example Author"},
            "Restrictions": {"value": ""}
        }
        client = _AsyncClient(self._asset_responses(metadata))
        with patch.object(branding.httpx, "AsyncClient", return_value=client):
            result = asyncio.run(branding._wikidata_asset(
                "Bangladesh", ("P154", "P94"), "Cricket", "national"))
        self.assertTrue(result["image_url"].startswith("https://upload.wikimedia.org/"))
        self.assertEqual(result["license"].split(" (")[0], "CC BY-SA 4.0")
        self.assertEqual(result["attribution"], "Example Author")
        self.assertEqual(len(client.calls), 3)

    def test_accepts_commons_image_without_license_metadata(self):
        client = _AsyncClient(self._asset_responses({}))
        with patch.object(branding.httpx, "AsyncClient", return_value=client):
            result = asyncio.run(branding._wikidata_asset(
                "Bangladesh", ("P154",), "Cricket", "national"))
        self.assertTrue(result["image_url"].startswith("https://upload.wikimedia.org/"))
        self.assertEqual(result["license"], "")

    def test_accepts_required_attribution_when_author_credit_is_missing(self):
        metadata = {
            "LicenseShortName": {"value": "CC BY 4.0"},
            "LicenseUrl": {"value": "https://creativecommons.org/licenses/by/4.0/"},
            "AttributionRequired": {"value": "true"},
        }
        client = _AsyncClient(self._asset_responses(metadata))
        with patch.object(branding.httpx, "AsyncClient", return_value=client):
            result = asyncio.run(branding._wikidata_asset(
                "Bangladesh", ("P154",), "Cricket", "national"))
        self.assertTrue(result["image_url"].startswith("https://upload.wikimedia.org/"))
        self.assertEqual(result["attribution"], "")

    def test_rejects_non_team_wikidata_entity_before_fetching_commons(self):
        client = _AsyncClient([_Response({"search": [{
            "id": "Q999", "label": "Bangladesh",
            "description": "sovereign country in South Asia"
        }]})])
        with patch.object(branding.httpx, "AsyncClient", return_value=client):
            result = asyncio.run(branding._wikidata_asset(
                "Bangladesh", ("P154",), "Cricket", "unknown"))
        self.assertEqual(result["image_url"], "")
        # One Wikidata search plus one entity-claims lookup; no Commons request.
        self.assertEqual(len(client.calls), 2)


    def test_accepts_structured_cricket_team_claim_when_description_is_sparse(self):
        claims = {
            "P641": [{"mainsnak": {"datavalue": {"value": {"id": "Q5375"}}}}],
        }
        self.assertTrue(branding._has_sport_team_claims(claims, "Cricket"))

    def test_commons_direct_search_fallback_accepts_licensed_crest(self):
        metadata = {
            "LicenseShortName": {"value": "CC BY-SA 4.0"},
            "LicenseUrl": {"value": "https://creativecommons.org/licenses/by-sa/4.0/"},
            "Artist": {"value": "Commons contributor"},
        }
        client = _AsyncClient([
            _Response({"search": [{
                "id": "Q1423651", "label": "South Africa",
                "description": "national cricket team"
            }]}),
            _Response({"entities": {"Q1423651": {
                "descriptions": {"en": {"value": "national cricket team"}},
                "claims": {"P641": [{
                    "mainsnak": {"datavalue": {"value": {"id": "Q5375"}}}
                }]}
            }}}),
            _Response({"query": {"search": [
                {"title": "File:South Africa rugby team crest.svg"},
                {"title": "File:South Africa cricket team crest.svg"},
            ]}}),
            _Response({"query": {"pages": {"1": {
                "title": "File:South Africa cricket team crest.svg",
                "canonicalurl": "https://commons.wikimedia.org/wiki/File:South_Africa_cricket_team_crest.svg",
                "imageinfo": [{
                    "thumburl": "https://upload.wikimedia.org/wikipedia/commons/thumb/crest.png",
                    "extmetadata": metadata
                }]
            }}}}),
        ])
        with patch.object(branding.httpx, "AsyncClient", return_value=client):
            result = asyncio.run(branding._wikidata_asset(
                "South Africa", ("P154", "P94"), "Cricket", "unknown"))
        self.assertTrue(result["image_url"].startswith("https://upload.wikimedia.org/"))
        self.assertEqual(result["source"], "Wikimedia Commons direct search")


    def test_commons_image_without_license_metadata_remains_usable(self):
        page = {
            "title": "File:Example crest.png",
            "canonicalurl": "https://commons.wikimedia.org/wiki/File:Example_crest.png",
            "imageinfo": [{
                "thumburl": "https://upload.wikimedia.org/wikipedia/commons/thumb/example.png",
                "extmetadata": {}
            }]
        }
        asset = branding._commons_metadata_asset(page)
        self.assertTrue(asset["image_url"])
        self.assertFalse(asset["review_required"])
        self.assertFalse(branding._asset_requires_manual_review(asset))

    def test_commons_attribution_metadata_does_not_block_authorized_source(self):
        page = {
            "title": "File:Example crest.png",
            "canonicalurl": "https://commons.wikimedia.org/wiki/File:Example_crest.png",
            "imageinfo": [{
                "thumburl": "https://upload.wikimedia.org/wikipedia/commons/thumb/example.png",
                "extmetadata": {
                    "LicenseShortName": {"value": "CC BY 4.0"},
                    "LicenseUrl": {"value": "https://creativecommons.org/licenses/by/4.0/"},
                    "AttributionRequired": {"value": "true"}
                }
            }]
        }
        asset = branding._commons_metadata_asset(page)
        self.assertFalse(asset["review_required"])

    def test_commons_with_license_and_required_credit_does_not_require_review(self):
        page = {
            "title": "File:Example crest.png",
            "canonicalurl": "https://commons.wikimedia.org/wiki/File:Example_crest.png",
            "imageinfo": [{
                "thumburl": "https://upload.wikimedia.org/wikipedia/commons/thumb/example.png",
                "extmetadata": {
                    "LicenseShortName": {"value": "CC BY 4.0"},
                    "LicenseUrl": {"value": "https://creativecommons.org/licenses/by/4.0/"},
                    "AttributionRequired": {"value": "true"},
                    "Artist": {"value": "Example Artist"}
                }
            }]
        }
        asset = branding._commons_metadata_asset(page)
        self.assertFalse(asset["review_required"])
        self.assertFalse(branding._asset_requires_manual_review(asset))

    def test_schema_migration_releases_previously_pending_licensed_branding(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "branding.sqlite3"
            branding.ensure_branding_schema(db_path)
            from app.database import connect_sqlite
            with connect_sqlite(db_path) as db:
                db.execute(
                    "INSERT INTO match_branding(match_id,status,updated_at) VALUES(?,?,?)",
                    ("pending-match", "pending", "2026-12-12T00:00:00+00:00"))
            branding.ensure_branding_schema(db_path)
            with connect_sqlite(db_path) as db:
                row = db.execute(
                    "SELECT status,team1_license FROM match_branding WHERE match_id=?",
                    ("pending-match",)).fetchone()
            self.assertEqual(row["status"], "approved")
            self.assertEqual(row["team1_license"], "")



    def test_thesportsdb_returns_team_badge_and_country_only(self):
        client = _AsyncClient([_Response({"teams": [{
            "strTeam": "Arsenal", "strSport": "Soccer", "strCountry": "England",
            "strBadge": "https://www.thesportsdb.com/images/media/team/badge/arsenal.png"
        }]})])
        with patch.object(branding.httpx, "AsyncClient", return_value=client):
            result = asyncio.run(branding._thesportsdb_asset("Arsenal", "Football"))
        self.assertEqual(result["image_url"],
                         "https://www.thesportsdb.com/images/media/team/badge/arsenal.png")
        self.assertEqual(result["country"], "England")
        self.assertEqual(result["source"], "TheSportsDB (logo only)")
        self.assertEqual(len(client.calls), 1)
        self.assertIn("searchteams.php", client.calls[0][0])

    def test_thesportsdb_country_is_retained_when_badge_missing(self):
        client = _AsyncClient([_Response({"teams": [{
            "strTeam": "Bangladesh", "strSport": "Cricket", "strCountry": "Bangladesh",
            "strBadge": None
        }]})])
        with patch.object(branding.httpx, "AsyncClient", return_value=client):
            result = asyncio.run(branding._thesportsdb_asset("Bangladesh", "Cricket"))
        self.assertEqual(result["image_url"], "")
        self.assertEqual(result["country"], "Bangladesh")

    def test_footylogos_extracts_verified_team_page_image(self):
        class HtmlResponse:
            status_code = 200
            text = (
                '<meta property="og:title" content="Arsenal Logo PNG &amp; SVG Download">'
                '<meta property="og:image" content="https://cdn.footylogos.com/arsenal.png">'
            )
        client = _AsyncClient([HtmlResponse()])
        with patch.object(branding.httpx, "AsyncClient", return_value=client):
            result = asyncio.run(branding._footylogos_asset("Arsenal"))
        self.assertEqual(result["image_url"], "https://cdn.footylogos.com/arsenal.png")
        self.assertEqual(result["source"], "FootyLogos.com")
        self.assertIn("/logos/arsenal", result["source_page"])

if __name__ == "__main__":
    unittest.main()

from fastapi.testclient import TestClient

from app.main import create_app


def test_personalization_put_and_get() -> None:
    app = create_app()
    with TestClient(app) as client:
        user_id = "u_profile_1"
        payload = {
            "job": "Investor",
            "sector_type": "Private",
            "institution": "Capital Partners",
            "language_pref": "en",
        }
        put_resp = client.put(f"/api/v1/users/{user_id}/personalization", json=payload)
        assert put_resp.status_code == 200
        put_body = put_resp.json()
        assert put_body["user_id"] == user_id
        assert put_body["job"] == "Investor"
        assert put_body["sector_type"] == "Private"
        assert put_body["institution"] == "Capital Partners"

        get_resp = client.get(f"/api/v1/users/{user_id}/personalization")
        assert get_resp.status_code == 200
        get_body = get_resp.json()
        assert get_body["job"] == "Investor"
        assert get_body["sector_type"] == "Private"
        assert get_body["institution"] == "Capital Partners"

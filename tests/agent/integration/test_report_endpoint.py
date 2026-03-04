from fastapi.testclient import TestClient

from app.main import create_app


def test_report_endpoint_returns_downloadable_attachment() -> None:
    app = create_app()
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/report",
            json={
                "user_id": "u_report",
                "conversation_id": "c_report",
                "question": "Prepare a complete report on transport and infrastructure policy",
                "format": "pdf",
                "mode": "thinking",
            },
        )
        assert response.status_code == 200
        assert response.headers.get("content-type") == "application/pdf"
        disposition = response.headers.get("content-disposition", "")
        assert "attachment" in disposition
        assert "policy_report.pdf" in disposition
        assert response.content.startswith(b"%PDF-")
        assert len(response.content) > 50


def test_report_endpoint_supports_docx_download() -> None:
    app = create_app()
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/report",
            json={
                "user_id": "u_report_docx",
                "conversation_id": "c_report_docx",
                "question": "Prepare a complete report on education reform",
                "format": "docx",
                "mode": "thinking",
            },
        )
        assert response.status_code == 200
        assert (
            response.headers.get("content-type")
            == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        disposition = response.headers.get("content-disposition", "")
        assert "policy_report.docx" in disposition
        assert response.content.startswith(b"PK")

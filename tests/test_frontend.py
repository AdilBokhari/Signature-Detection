from __future__ import annotations

from unittest.mock import patch

from fastapi.testclient import TestClient
from pathspec import GitIgnoreSpec

from app.main import create_app
from app.settings import ROOT, Settings


def test_frontend_routes_assets_and_configuration():
    with TestClient(create_app(Settings())) as client:
        for route in ("/", "/login", "/signup", "/workspace"):
            response = client.get(route)
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/html")
            assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
            assert response.headers["cache-control"] == "no-store"
        assert client.get("/static/app.js").status_code == 200
        assert client.get("/static/styles.css").status_code == 200
        assert client.get("/ui/config").json() == {
            "max_upload_bytes": 20 * 1024 * 1024,
            "accounts_enabled": False,
        }
        assert client.get("/users/me").status_code == 503


def test_vercel_caps_upload_size_even_when_local_env_requests_twenty_mb():
    with patch.dict("os.environ", {"VERCEL": "1", "SIGNATURE_MAX_UPLOAD_MB": "20"}):
        settings = Settings.from_environment()
    assert settings.max_upload_bytes == 4 * 1024 * 1024
    assert settings.direct_image_urls is True


def test_vercel_uploads_only_runtime_files_and_model():
    spec = GitIgnoreSpec.from_lines((ROOT / ".vercelignore").read_text().splitlines())
    for path in (
        "app/main.py",
        "app/static/index.html",
        "vendor/yolox/models/yolox.py",
        "signature_yolox/api_model/model.pth",
        "signature_yolox/api_model/metadata.json",
        "pyproject.toml",
        "uv.lock",
        "vercel.json",
    ):
        assert not spec.match_file(path), path
    for path in (
        ".env",
        ".env.vercel",
        ".venv/Lib/site-packages/torch/a.dll",
        ".artifacts/report.json",
        "Datasets/page.png",
        "Signature_Detection_YOLOX_Tiny.ipynb",
        "signature_yolox/outputs/best_ckpt.pth",
        "signature_yolox/merged_coco/train2017/page.png",
        "signature_yolox/api_model/accidental-training-checkpoint.pth",
        "app/__pycache__/main.pyc",
    ):
        assert spec.match_file(path), path


def test_explicit_s3_credentials_ignore_platform_aws_session_token():
    with patch.dict(
        "os.environ",
        {
            "S3_ACCESS_KEY_ID": "app-owned-access",
            "S3_SECRET_ACCESS_KEY": "app-owned-secret",
            "S3_REGION": "eu-west-1",
            "AWS_SESSION_TOKEN": "platform-placeholder",
        },
    ):
        settings = Settings.from_environment()
    assert settings.s3_access_key == "app-owned-access"
    assert settings.s3_session_token is None
    assert settings.s3_region == "eu-west-1"

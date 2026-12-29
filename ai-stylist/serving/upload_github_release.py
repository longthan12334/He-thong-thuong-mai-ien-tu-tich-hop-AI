"""
Tự động nén `.tar.gz` và đẩy artifacts huấn luyện lên GitHub Release của repo `ducmanh-jr/AI_styles`
(không bị giới hạn 100 MB của `git push`; mỗi file asset GitHub Release hỗ trợ tới 2 GB).

Bảo mật: KHÔNG BAO GIỜ in hoặc ghi log giá trị `GH_TOKEN` / `GITHUB_TOKEN`.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_REPO = "ducmanh-jr/AI_styles"
DEFAULT_TAG = "v1-artifacts"
API_BASE = "https://api.github.com"
UPLOAD_HOST = "uploads.github.com"


def get_gh_token() -> str:
    """Lấy token từ GH_TOKEN / GITHUB_TOKEN hoặc Kaggle Secrets (nếu có)."""
    token = (os.getenv("GH_TOKEN") or os.getenv("GITHUB_TOKEN") or "").strip()
    if token:
        return token
    try:
        from kaggle_secrets import UserSecretsClient  # type: ignore

        secret = UserSecretsClient().get_secret("GH_TOKEN")
        if secret:
            return str(secret).strip()
    except Exception:
        pass
    return ""


def _gh_request(
    method: str,
    url: str,
    token: str,
    payload: dict[str, Any] | None = None,
    timeout: int = 30,
) -> tuple[int, Any]:
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "User-Agent": "aethelgard-ai-stylist-backup",
    }
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(body) if body.strip() else {}
        except json.JSONDecodeError:
            parsed = {"message": body[:300]}
        return exc.code, parsed


def verify_token(repo: str, token: str) -> bool:
    """Kiểm tra token và quyền push vào repo trước khi bắt đầu train 8 tiếng."""
    if not token:
        raise RuntimeError("Thiếu GH_TOKEN.")
    status, data = _gh_request("GET", f"{API_BASE}/repos/{repo}", token)
    if status == 401:
        raise RuntimeError("GH_TOKEN không hợp lệ hoặc đã hết hạn (HTTP 401).")
    if status == 404:
        raise RuntimeError(f"Không tìm thấy repo '{repo}' hoặc GH_TOKEN thiếu quyền truy cập (HTTP 404).")
    if status >= 400:
        msg = data.get("message", "") if isinstance(data, dict) else ""
        raise RuntimeError(f"Kiểm tra repo '{repo}' thất bại (HTTP {status}): {msg}")

    perms = data.get("permissions") or {}
    can_push = bool(perms.get("push") or perms.get("admin") or perms.get("maintain"))
    if not can_push:
        raise RuntimeError(f"GH_TOKEN không có quyền ghi/tạo Release vào repo '{repo}' (push={perms.get('push')}).")
    print(f"[Backup] Đã xác minh GH_TOKEN hợp lệ cho repo '{repo}' (push=True).", flush=True)
    return True


def _tar_filter_no_checkpoints(tarinfo: tarfile.TarInfo) -> tarfile.TarInfo | None:
    parts = Path(tarinfo.name).parts
    if any(p.startswith("checkpoint-") for p in parts):
        return None
    return tarinfo


def build_archive(paths: list[Path], out_tar: Path, exclude_checkpoints: bool = True) -> Path:
    """Đóng gói các file/thư mục tồn tại thành `.tar.gz` (compresslevel=1 để nén nhanh)."""
    existing = [p for p in paths if p.exists()]
    if not existing:
        raise FileNotFoundError("Không có file/thư mục nào tồn tại để đóng gói backup.")

    out_tar.parent.mkdir(parents=True, exist_ok=True)
    filt = _tar_filter_no_checkpoints if exclude_checkpoints else None
    with tarfile.open(out_tar, mode="w:gz", compresslevel=1) as tf:
        for p in existing:
            tf.add(p, arcname=p.name, filter=filt)

    size_mb = out_tar.stat().st_size / (1024 * 1024)
    print(f"[Backup] Đã nén {len(existing)} mục -> {out_tar.name} ({size_mb:.1f} MB).", flush=True)
    return out_tar


def get_or_create_release(repo: str, tag: str, token: str) -> dict[str, Any]:
    status, data = _gh_request("GET", f"{API_BASE}/repos/{repo}/releases/tags/{tag}", token)
    if status == 200 and isinstance(data, dict):
        return data
    if status != 404:
        msg = data.get("message", "") if isinstance(data, dict) else ""
        raise RuntimeError(f"Lỗi truy vấn Release '{tag}' (HTTP {status}): {msg}")

    create_payload = {
        "tag_name": tag,
        "name": f"Aethelgard AI Stylist ({tag})",
        "body": "Auto-backed up training artifacts from Kaggle 2x T4.",
        "draft": False,
        "prerelease": False,
    }
    status, created = _gh_request("POST", f"{API_BASE}/repos/{repo}/releases", token, payload=create_payload)
    if status not in (200, 201) or not isinstance(created, dict):
        msg = created.get("message", "") if isinstance(created, dict) else ""
        raise RuntimeError(f"Lỗi tạo Release '{tag}' (HTTP {status}): {msg}")
    print(f"[Backup] Đã tạo Release mới: {tag}", flush=True)
    return created


def delete_existing_asset(repo: str, release: dict[str, Any], asset_name: str, token: str) -> None:
    for asset in release.get("assets") or []:
        if asset.get("name") == asset_name and asset.get("id") is not None:
            aid = asset["id"]
            status, _ = _gh_request("DELETE", f"{API_BASE}/repos/{repo}/releases/assets/{aid}", token)
            if status in (200, 204):
                print(f"[Backup] Đã xóa asset cũ '{asset_name}' trước khi ghi đè.", flush=True)


def _upload_via_curl(url: str, archive_path: Path, token: str) -> dict[str, Any]:
    cmd = [
        "curl", "-sS", "--fail-with-body", "-X", "POST",
        "-H", "Accept: application/vnd.github+json",
        "-H", f"Authorization: Bearer {token}",
        "-H", "Content-Type: application/gzip",
        "--data-binary", f"@{archive_path}",
        url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()[:300]
        raise RuntimeError(f"curl upload failed (code={proc.returncode}): {err}")
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


def _upload_via_http_client(upload_path: str, archive_path: Path, token: str) -> dict[str, Any]:
    file_size = archive_path.stat().st_size
    conn = http.client.HTTPSConnection(UPLOAD_HOST, timeout=900)
    try:
        conn.putrequest("POST", upload_path)
        conn.putheader("Accept", "application/vnd.github+json")
        conn.putheader("Authorization", f"Bearer {token}")
        conn.putheader("User-Agent", "aethelgard-ai-stylist-backup")
        conn.putheader("Content-Type", "application/gzip")
        conn.putheader("Content-Length", str(file_size))
        conn.endheaders()
        with archive_path.open("rb") as f:
            while True:
                chunk = f.read(1 << 20)
                if not chunk:
                    break
                conn.send(chunk)
        resp = conn.getresponse()
        body = resp.read().decode("utf-8", errors="replace")
        if resp.status not in (200, 201):
            raise RuntimeError(f"HTTP upload failed ({resp.status}): {body[:300]}")
        return json.loads(body) if body.strip() else {}
    finally:
        conn.close()


def upload_asset(
    repo: str,
    tag: str,
    archive_path: Path,
    asset_name: str,
    token: str,
    retries: int = 3,
) -> str:
    size_bytes = archive_path.stat().st_size
    if size_bytes > 1_990_000_000:
        print(
            f"[Backup][WARN] File '{asset_name}' nặng {size_bytes / 1e9:.2f} GB, sát giới hạn 2 GB của GitHub Release!",
            flush=True,
        )

    release = get_or_create_release(repo, tag, token)
    release_id = release["id"]
    delete_existing_asset(repo, release, asset_name, token)

    encoded_name = urllib.parse.quote(asset_name)
    upload_path = f"/repos/{repo}/releases/{release_id}/assets?name={encoded_name}"
    upload_url = f"https://{UPLOAD_HOST}{upload_path}"
    use_curl = shutil.which("curl") is not None

    backoffs = (5, 15, 30)
    last_exc: Exception | None = None
    for attempt in range(1, max(1, retries) + 1):
        try:
            print(f"[Backup] Uploading '{asset_name}' lên {repo}@{tag} (lần {attempt}/{retries})...", flush=True)
            if use_curl:
                resp = _upload_via_curl(upload_url, archive_path, token)
            else:
                resp = _upload_via_http_client(upload_path, archive_path, token)
            dl_url = str(resp.get("browser_download_url") or "")
            print(f"[Backup] THÀNH CÔNG: {dl_url or asset_name}", flush=True)
            return dl_url
        except Exception as exc:
            last_exc = exc
            print(f"[Backup][WARN] Lần {attempt} thất bại: {exc}", flush=True)
            if attempt < retries:
                time.sleep(backoffs[min(attempt - 1, len(backoffs) - 1)])

    raise RuntimeError(f"Upload '{asset_name}' thất bại sau {retries} lần thử: {last_exc}")


def backup_paths(
    paths: list[Path],
    asset_name: str,
    *,
    repo: str | None = None,
    tag: str | None = None,
    exclude_checkpoints: bool = True,
    dry_run: bool = False,
) -> str | None:
    repo = (repo or os.getenv("GH_REPO") or DEFAULT_REPO).strip()
    tag = (tag or os.getenv("RELEASE_TAG") or DEFAULT_TAG).strip()
    token = get_gh_token()

    if not dry_run and not token:
        print(f"[Backup] Bỏ qua upload '{asset_name}' vì chưa đặt GH_TOKEN.", flush=True)
        return None

    existing = [p for p in paths if p.exists()]
    if not existing:
        print(f"[Backup] Bỏ qua '{asset_name}' vì chưa có file nào tồn tại.", flush=True)
        return None

    tmp_root = Path("/tmp") if Path("/tmp").exists() else Path(tempfile.gettempdir())
    with tempfile.TemporaryDirectory(dir=str(tmp_root)) as td:
        tar_path = Path(td) / asset_name
        build_archive(existing, tar_path, exclude_checkpoints=exclude_checkpoints)
        if dry_run:
            with tarfile.open(tar_path, "r:gz") as tf:
                names = tf.getnames()
            print(f"[Backup][DRY-RUN] Nội dung ({len(names)} mục): {names[:20]}", flush=True)
            return str(tar_path)
        return upload_asset(repo, tag, tar_path, asset_name, token)


def restore_asset(
    asset_name: str,
    extract_dir: Path,
    *,
    repo: str | None = None,
    tag: str | None = None,
) -> bool:
    """Tải và giải nén 1 asset từ GitHub Release (hỗ trợ cả repo public và private khi có GH_TOKEN).
    Trả về True nếu khôi phục thành công, False nếu chưa có asset (404)."""
    repo = (repo or os.getenv("GH_REPO") or DEFAULT_REPO).strip()
    tag = (tag or os.getenv("RELEASE_TAG") or DEFAULT_TAG).strip()
    token = get_gh_token()

    download_url = f"https://github.com/{repo}/releases/download/{tag}/{urllib.parse.quote(asset_name)}"
    accept_header = "application/octet-stream"
    if token:
        status, data = _gh_request("GET", f"{API_BASE}/repos/{repo}/releases/tags/{tag}", token)
        if status == 404:
            print(f"[Restore] Chưa có Release '{tag}' trên {repo}.", flush=True)
            return False
        if status == 200 and isinstance(data, dict):
            asset = next((a for a in (data.get("assets") or []) if a.get("name") == asset_name), None)
            if asset is None:
                print(f"[Restore] Không thấy asset '{asset_name}' trong Release '{tag}'.", flush=True)
                return False
            download_url = str(asset.get("url") or download_url)

    extract_dir.mkdir(parents=True, exist_ok=True)
    tmp_root = Path("/tmp") if Path("/tmp").exists() else Path(tempfile.gettempdir())
    with tempfile.TemporaryDirectory(dir=str(tmp_root)) as td:
        tar_path = Path(td) / asset_name
        print(f"[Restore] Đang tải '{asset_name}' từ {repo}@{tag}...", flush=True)
        if shutil.which("curl") is not None:
            cmd = ["curl", "-fSL", "--retry", "3", "--retry-delay", "5", "-o", str(tar_path)]
            if token:
                cmd.extend(["-H", f"Authorization: Bearer {token}", "-H", f"Accept: {accept_header}"])
            cmd.append(download_url)
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                print(f"[Restore][WARN] Tải '{asset_name}' thất bại (code={proc.returncode}): {(proc.stderr or '').strip()[:240]}", flush=True)
                return False
        else:
            headers = {"User-Agent": "aethelgard-ai-stylist-restore"}
            if token:
                headers["Authorization"] = f"Bearer {token}"
                headers["Accept"] = accept_header
            req = urllib.request.Request(download_url, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=900) as resp, tar_path.open("wb") as out_f:
                    shutil.copyfileobj(resp, out_f)
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    print(f"[Restore] Không tìm thấy '{asset_name}' (HTTP 404).", flush=True)
                    return False
                print(f"[Restore][WARN] Tải '{asset_name}' lỗi HTTP {exc.code}.", flush=True)
                return False

        size_mb = tar_path.stat().st_size / (1024 * 1024)
        print(f"[Restore] Đang giải nén '{asset_name}' ({size_mb:.1f} MB) -> {extract_dir}", flush=True)
        with tarfile.open(tar_path, "r:gz") as tf:
            tf.extractall(extract_dir)
    print(f"[Restore] THÀNH CÔNG: '{asset_name}' -> {extract_dir}", flush=True)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="Đóng gói & đẩy artifacts lên GitHub Release")
    parser.add_argument("--repo", default=os.getenv("GH_REPO", DEFAULT_REPO))
    parser.add_argument("--tag", default=os.getenv("RELEASE_TAG", DEFAULT_TAG))
    parser.add_argument("--asset-name", default="artifacts.tar.gz")
    parser.add_argument("--include-checkpoints", action="store_true")
    parser.add_argument("--verify", action="store_true", help="Chỉ kiểm tra GH_TOKEN & quyền ghi repo")
    parser.add_argument("--dry-run", action="store_true", help="Chỉ đóng gói thử, không upload")
    parser.add_argument("paths", nargs="*", help="Danh sách file/thư mục cần đóng gói")
    args = parser.parse_args()

    if args.verify:
        token = get_gh_token()
        verify_token(args.repo, token)
        return

    if not args.paths:
        raise SystemExit("Cần truyền ít nhất 1 đường dẫn hoặc dùng --verify.")

    backup_paths(
        [Path(p) for p in args.paths],
        args.asset_name,
        repo=args.repo,
        tag=args.tag,
        exclude_checkpoints=not args.include_checkpoints,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    main()

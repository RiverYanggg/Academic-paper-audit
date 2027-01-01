"""`preflight dblp`: download, resume, check and build the index. All offline."""

import gzip
import hashlib
from types import SimpleNamespace

import pytest
import requests
from auditcore import dblp_local

XML = (
    "<dblp>\n"
    + "".join(
        f'<article key="journals/corr/abs-2301-0000{i}">\n<author>Ann Lee</author>\n<title>Widget paper {i}.</title>\n'
        f"<year>2023</year>\n</article>\n"
        for i in range(5)
    )
    + "</dblp>\n"
)
DATA = gzip.compress(XML.encode("iso-8859-1"))


class Site:
    """dblp.org：支持断点续传；cut 是每次连接最多发送的字节数。"""

    def __init__(self, data=DATA, md5=None, cut=None):
        self.data, self.cut, self.asked = data, cut, []
        self.md5 = md5 or hashlib.md5(data).hexdigest()

    def get(self, url, headers=None, stream=False, timeout=None):
        r = requests.Response()
        if url.endswith(".md5"):
            r.status_code, r._content = 200, f"{self.md5}  dblp.xml.gz\n".encode()
            return r
        start = int(((headers or {}).get("Range") or "bytes=0-")[6:-1])
        self.asked.append(start)
        body = self.data[start:]
        r.status_code = 416 if start and not body else 206 if start else 200
        r.headers["Content-Length"] = str(len(body))

        def chunks(_):
            yield body[: self.cut]
            if self.cut and len(body) > self.cut:
                raise requests.ConnectionError("cut")

        r.iter_content = chunks
        r.close = lambda: None
        return r


def disk(monkeypatch, gb):
    monkeypatch.setattr(dblp_local.shutil, "disk_usage", lambda p: SimpleNamespace(free=gb * 10**9))


@pytest.fixture
def install(tmp_path, monkeypatch):
    disk(monkeypatch, 100)
    monkeypatch.setattr(dblp_local.time, "sleep", lambda s: None)

    def run(site):
        monkeypatch.setattr(dblp_local.requests, "get", site.get)
        return dblp_local.install(tmp_path / "dblp.sqlite", progress=lambda s: None)

    return run


def test_a_broken_download_continues_where_it_stopped(install, tmp_path):
    site = Site(cut=60)
    assert install(site) == 5
    assert site.asked[:3] == [0, 60, 120]
    assert dblp_local.search("Widget paper 3", path=tmp_path / "dblp.sqlite")[0][1] == ["Ann Lee"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["dblp.sqlite", "dblp_venues.sqlite"]  # 压缩包和临时文件不留下


def test_an_interrupted_command_continues_next_time(install, tmp_path):
    site = Site()
    (tmp_path / f".dblp-{site.md5}.part").write_bytes(DATA[:150])
    (tmp_path / ".dblp-0123.part").write_bytes(b"old")  # 上一版没下完的，接不上
    assert install(site) == 5 and site.asked == [150]
    (tmp_path / f".dblp-{site.md5}.part").write_bytes(DATA)  # 下完了但没来得及建
    assert install(site) == 5


def test_a_wrong_file_never_replaces_the_index(install, tmp_path):
    (tmp_path / "dblp.sqlite").write_bytes(b"old index")
    with pytest.raises(ValueError, match="checksum"):
        install(Site(md5="0" * 32))
    assert [p.name for p in tmp_path.iterdir()] == ["dblp.sqlite"] and (tmp_path / "dblp.sqlite").read_bytes() == b"old index"


def test_a_full_disk_is_reported_before_the_download(tmp_path, monkeypatch, capsys):
    disk(monkeypatch, 1)
    monkeypatch.setattr(dblp_local.requests, "get", lambda *a, **k: pytest.fail("no download expected"))
    monkeypatch.setattr(dblp_local, "DEFAULT", tmp_path / "x" / "dblp.sqlite")
    monkeypatch.setattr(dblp_local.install, "__defaults__", (tmp_path / "x" / "dblp.sqlite", print))
    assert dblp_local.main([]) == 1 and "1.0 GB free" in capsys.readouterr().err


def test_the_command_reaches_the_installer(monkeypatch):
    from web.cli import main

    monkeypatch.setattr(dblp_local, "main", lambda args: args)
    assert main(["dblp", "file.xml.gz"]) == ["file.xml.gz"]


def test_an_update_is_used_at_once(install, tmp_path):
    db = tmp_path / "dblp.sqlite"
    install(Site())
    assert dblp_local.versions("Widget paper 9", path=db) == []
    install(Site(gzip.compress(XML.replace("Widget paper 4", "Widget paper 9").encode("iso-8859-1"))))
    assert len(dblp_local.versions("Widget paper 9", path=db)) == 1

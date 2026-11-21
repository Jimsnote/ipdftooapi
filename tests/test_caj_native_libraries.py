from pathlib import Path

VENDOR = Path(__file__).resolve().parents[1] / "vendor" / "caj2pdf"


def test_linux_jbig_libraries_are_included_in_deployments():
    for name in ("libjbigdec.so", "libjbig2codec.so"):
        path = VENDOR / name
        assert path.exists(), f"{name} 缺失，git archive 部署后 CAJ 会失败"
        with path.open("rb") as f:
            assert f.read(4) == b"\x7fELF"


def test_caj_native_wrapper_and_header_are_versioned():
    assert (VENDOR / "decode_jbig2data_c.c").exists()
    assert (VENDOR / "jbig2.h").exists()

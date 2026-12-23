"""Metadata and advice never decode an unknown file, even after suffix changes."""
import pytest

from filesystem import Denied


@pytest.mark.parametrize("magic,candidate", [
    (b"\x93NUMPY\x01\x00", "NPY"), (b"\x89HDF\r\n\x1a\n", "HDF5"),
    (b"%PDF-1.5\n", "PDF"), (b"PK\x03\x04", "ZIP"), (b"\x03\x16\x11", "格式"),
])
def test_probe_only_for_explicit_unknown_read(files, grant, magic, candidate):
    lib, g = grant
    file = files / "raw.bin"
    file.write_bytes(magic + b"SecretPayload" * 200)
    ls = lib.listing(g)
    assert ls["entries"][0]["type"] == "metadata_only"
    assert ls["entries"][0]["skip_reason"] == "unsupported"
    result = lib.search(g, "SecretPayload")
    assert not result["results"] and not result["scope_complete"]
    with pytest.raises(Denied) as err:
        lib.read(g, file.name)
    assert err.value.code == "unsupported"
    assert candidate in str(err.value) and "字节" in str(err.value)
    assert "SecretPayload" not in str((ls, result, str(err.value), g.progress, lib.recent))


def test_text_suffix_does_not_make_pdf_body_searchable(files, grant):
    lib, g = grant
    (files / "wrong.txt").write_bytes(b"%PDF-1.7\n1 0 obj\n((SecretPayload))\nendobj\n%%EOF")
    assert not lib.search(g, "SecretPayload")["results"]
    with pytest.raises(Denied) as err:
        lib.read(g, "wrong.txt")
    assert err.value.code == "unsupported"


def test_protected_candidate_has_no_format_hint(files, grant):
    lib, g = grant
    (files / "private-key.bin").write_bytes(b"\x93NUMPY")
    assert not lib.listing(g)["entries"]
    with pytest.raises(Denied) as denied:
        lib.read(g, "private-key.bin")
    assert "NPY" not in str(denied.value)

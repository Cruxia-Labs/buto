# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""The record folder.

    <record>/manifest.json            {"format": "buto-record/1", "record": "<32 hex>"}
    <record>/receipts/000000.json     one signed entry per file; the file number is its sequence number
    <record>/blobs/sha256/<64 hex>    bytes, named by their own SHA-256

Nothing else belongs in a record. A reader refuses any other file, any blob whose
bytes do not hash to its name, and any gap in the entry numbers. Reading never
writes. RECORD_SPEC.md section "Folder" is the rule; this file follows it.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import zipfile

import er1_verify as er1

from . import RECORD_FORMAT
from .receipt import canonical, entry_hash, sha256_ref

MAX_ENTRY_BYTES = 1 << 20
MAX_BLOB_BYTES = 8 << 20
MAX_FILES = 20000
MAX_TOTAL_BYTES = 256 << 20
_ENTRY_NAME = re.compile(r"^receipts/([0-9]{6})\.json\Z")
_BLOB_NAME = re.compile(r"^blobs/sha256/([0-9a-f]{64})\Z")
_RECORD_ID = re.compile(r"^[0-9a-f]{32}\Z")


class RecordError(Exception):
    """The folder is not a readable record. This is a verdict about the folder."""


def _check_manifest(manifest) -> dict:
    if (not isinstance(manifest, dict) or set(manifest) != {"format", "record"}
            or manifest["format"] != RECORD_FORMAT
            or not isinstance(manifest["record"], str) or not _RECORD_ID.match(manifest["record"])):
        raise RecordError("manifest.json is not a buto-record/1 manifest")
    return manifest


class Record:
    def __init__(self, path: str, manifest: dict, entries: list):
        self.path = path
        self.manifest = manifest
        self.record_id = manifest["record"]
        self.root = sha256_ref(canonical(manifest))
        self.entries = entries

    # ---- create / open -----------------------------------------------------------------
    @classmethod
    def create(cls, path: str, record_id: str | None = None) -> "Record":
        if os.path.exists(path):
            raise RecordError(f"'{path}' already exists; buto never overwrites a record")
        record_id = record_id or os.urandom(16).hex()
        manifest = _check_manifest({"format": RECORD_FORMAT, "record": record_id})
        os.makedirs(os.path.join(path, "receipts"))
        os.makedirs(os.path.join(path, "blobs", "sha256"))
        with open(os.path.join(path, "manifest.json"), "wb") as fh:
            fh.write(canonical(manifest) + b"\n")
        return cls(path, manifest, [])

    @classmethod
    def open(cls, path: str) -> "Record":
        if not os.path.isdir(path):
            raise RecordError(f"'{path}' is not a folder")
        names = sorted(_listing(path))
        try:
            with open(os.path.join(path, "manifest.json"), "rb") as fh:
                manifest = _check_manifest(er1.load_document(fh.read(MAX_ENTRY_BYTES).decode("utf-8")))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise RecordError(f"manifest.json cannot be read: {exc}") from None
        entries, expect = [], 0
        for name in names:
            if name == "manifest.json":
                continue
            if _BLOB_NAME.match(name):
                full = os.path.join(path, name)
                if os.path.getsize(full) > MAX_BLOB_BYTES:
                    raise RecordError(f"blob {name[13:25]} is too large")
                with open(full, "rb") as fh:
                    if hashlib.sha256(fh.read()).hexdigest() != name[13:]:
                        raise RecordError(f"blob {name[13:25]}... does not hash to its name")
                continue
            m = _ENTRY_NAME.match(name)
            if not m:
                raise RecordError(f"unexpected file in the record: {name}")
            if int(m.group(1)) != expect:
                raise RecordError(f"entry {expect:06d} is missing")
            full = os.path.join(path, name)
            if os.path.getsize(full) > MAX_ENTRY_BYTES:
                raise RecordError(f"{name} is too large to be an entry")
            try:
                with open(full, "rb") as fh:
                    doc = er1.load_document(fh.read().decode("utf-8"))
            except (OSError, ValueError, UnicodeDecodeError) as exc:
                raise RecordError(f"{name} cannot be read: {exc}") from None
            if not isinstance(doc, dict):
                raise RecordError(f"{name} is not an entry")
            entries.append(doc)
            expect += 1
        return cls(path, manifest, entries)

    # ---- entries -----------------------------------------------------------------------
    def head(self) -> str:
        return entry_hash(self.entries[-1]) if self.entries else self.root

    def append(self, entry: dict) -> None:
        seq = len(self.entries)
        full = os.path.join(self.path, "receipts", f"{seq:06d}.json")
        data = json.dumps(entry, indent=1, ensure_ascii=True).encode("ascii") + b"\n"
        fd = os.open(full, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        self.entries.append(entry)

    # ---- blobs -------------------------------------------------------------------------
    def put_blob(self, data: bytes) -> str:
        if len(data) > MAX_BLOB_BYTES:
            raise RecordError("a blob may not be larger than 8 MiB")
        digest = hashlib.sha256(data).hexdigest()
        full = os.path.join(self.path, "blobs", "sha256", digest)
        if not os.path.exists(full):
            with open(full, "wb") as fh:
                fh.write(data)
        return "sha256:" + digest

    def get_blob(self, ref: str) -> bytes:
        if not (isinstance(ref, str) and re.match(r"^sha256:[0-9a-f]{64}\Z", ref)):
            raise RecordError("a blob is named by 'sha256:' and 64 hex digits")
        full = os.path.join(self.path, "blobs", "sha256", ref[7:])
        try:
            if os.path.getsize(full) > MAX_BLOB_BYTES:
                raise RecordError(f"blob {ref[:19]} is too large")
            with open(full, "rb") as fh:
                data = fh.read()
        except OSError:
            raise RecordError(f"blob {ref[:19]} is missing from the record") from None
        if hashlib.sha256(data).hexdigest() != ref[7:]:
            raise RecordError(f"blob {ref[:19]} does not hash to its name")
        return data


def _listing(path: str) -> list:
    """Relative names of every file in the folder. Symbolic links are refused."""
    out = []
    for dirpath, dnames, fnames in os.walk(path):
        for name in dnames + fnames:
            if os.path.islink(os.path.join(dirpath, name)):
                raise RecordError("a record may not contain symbolic links")
        for name in dnames:
            rel = os.path.relpath(os.path.join(dirpath, name), path).replace(os.sep, "/")
            if rel not in ("receipts", "blobs", "blobs/sha256"):
                raise RecordError(f"unexpected folder in the record: {rel}")
        for fn in fnames:
            if fn == ".DS_Store":
                continue
            out.append(os.path.relpath(os.path.join(dirpath, fn), path).replace(os.sep, "/"))
            if len(out) > MAX_FILES:
                raise RecordError("too many files to be a record")
    return out


# ---- one file to pass around ----------------------------------------------------------

def export_zip(path: str, zip_path: str) -> None:
    """Write the record as one zip. Same record, same bytes: sorted names, fixed dates."""
    names = sorted(_listing(path))
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in names:
            if not (name == "manifest.json" or _ENTRY_NAME.match(name) or _BLOB_NAME.match(name)):
                raise RecordError(f"unexpected file in the record: {name}")
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            info.create_system = 3
            with open(os.path.join(path, name), "rb") as fh:
                zf.writestr(info, fh.read())


def import_zip(zip_path: str, dest: str) -> None:
    """Unpack a record zip into a new folder. Only record files are accepted."""
    if os.path.exists(dest):
        raise RecordError(f"'{dest}' already exists; buto never overwrites a record")
    try:
        zf = zipfile.ZipFile(zip_path)
    except (OSError, zipfile.BadZipFile) as exc:
        raise RecordError(f"'{zip_path}' is not a zip file: {exc}") from None
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_FILES:
            raise RecordError("too many files to be a record")
        total, seen = 0, set()
        for info in infos:
            name = info.filename
            is_entry, is_blob = _ENTRY_NAME.match(name), _BLOB_NAME.match(name)
            if not (name == "manifest.json" or is_entry or is_blob) or name in seen:
                raise RecordError(f"unexpected or repeated member in the zip: {name!r}")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise RecordError("a record may not contain symbolic links")
            limit = MAX_BLOB_BYTES if is_blob else MAX_ENTRY_BYTES
            if info.file_size > limit:
                raise RecordError(f"member {name} is too large")
            total += info.file_size
            if total > MAX_TOTAL_BYTES:
                raise RecordError("the zip is too large to be a record")
            seen.add(name)
        os.makedirs(os.path.join(dest, "receipts"))
        os.makedirs(os.path.join(dest, "blobs", "sha256"))
        for info in infos:
            with zf.open(info) as src:
                data = src.read(MAX_BLOB_BYTES + 1)
            if len(data) != info.file_size:
                raise RecordError(f"member {info.filename} has a false size")
            with open(os.path.join(dest, *info.filename.split("/")), "wb") as fh:
                fh.write(data)

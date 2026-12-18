"""Bounded, data-only DWSIM XML decoding. No archive extraction or XInclude."""

from io import BytesIO
from math import isfinite
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED

LIMIT = 32 * 1024**2


class _Tree(ET.TreeBuilder):
    depth = count = 0

    def doctype(self, *args):
        raise ValueError("DTD and entity declarations are prohibited")

    def start(self, tag, attrs):
        self.depth += 1
        self.count += 1
        if self.depth > 100 or self.count > 500_000:
            raise ValueError("XML structure exceeds limits")
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def read_xml(data, suffix):
    if len(data) > LIMIT:
        raise ValueError("Oversized DWSIM file")
    if suffix.lower() == ".dwxmz":
        with ZipFile(BytesIO(data)) as archive:
            items = archive.infolist()
            if len(items) > 64 or sum(i.file_size for i in items) > LIMIT:
                raise ValueError("Oversized ZIP contents")
            if any(i.flag_bits & 1 for i in items):
                raise ValueError("Encrypted ZIP")
            xml = [i for i in items if i.filename.lower().endswith((".xml", ".dwxml"))]
            if len(xml) != 1 or xml[0].compress_type not in (ZIP_STORED, ZIP_DEFLATED):
                raise ValueError("Expected exactly one stored or deflated XML member")
            with archive.open(xml[0]) as member:
                data = member.read(LIMIT + 1)
            if len(data) != xml[0].file_size or len(data) > LIMIT:
                raise ValueError("Invalid XML member size")
    elif suffix.lower() != ".dwxml":
        raise ValueError("Expected .dwxmz or .dwxml")
    root = ET.fromstring(data, parser=ET.XMLParser(target=_Tree()))
    if root.tag != "DWSIM_Simulation_Data":
        raise ValueError("Expected DWSIM_Simulation_Data")
    return root


def field(node, path, default=""):
    """Search direct paths across empty siblings, never arbitrary descendants."""
    values = {(x.text or "").strip() for x in node.findall(path)} - {""}
    if len(values) > 1:
        raise ValueError(f"Conflicting {path}: {sorted(values)}")
    return next(iter(values), default)


def number(node, path, default=""):
    raw = field(node, path, default)
    try:
        result = float(raw)
        if isfinite(result):
            return result
    except ValueError:
        pass
    raise ValueError(f"Expected finite {path}, got {raw!r}")


def series(node, container, tag):
    groups = [x.findall(tag) for x in node.findall(container) if x.findall(tag)]
    if len(groups) > 1:
        raise ValueError(f"Ambiguous populated {container}")
    return groups[0] if groups else []

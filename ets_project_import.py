"""Supplement xknxproject's result with the documented project comment attribute."""

from pathlib import Path
from xml.etree import ElementTree

from striprtf.striprtf import rtf_to_text
from xknxproject.zip import extract


def read_project_comment(path, password=None):
    """Use the library's ETS4/5/6 and encrypted-container handling, not a second importer.

    The normal XKNXProj parser remains responsible for all project data. Only the
    small project.xml is reopened, because xknxproject 3.12 drops this attribute.
    KNX Project Schema 23, section 3.1.1.1 documents ProjectInformation.Comment.
    """
    with extract(Path(path), password) as contents:
        with contents.open_project_meta() as stream:
            root = ElementTree.parse(stream).getroot()
    info = root.find("{*}Project/{*}ProjectInformation")
    comment = info.get("Comment", "") if info is not None else ""
    if comment.lstrip().startswith("{\\rtf"):
        comment = rtf_to_text(comment)
    return comment

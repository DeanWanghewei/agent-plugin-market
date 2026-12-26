"""Compare two authorized release archives without extracting files to disk."""
from difflib import unified_diff
from itertools import islice
import json

from .package import DOCUMENTS, archive, digest, document_text, executables


def snapshot(row, bundle):
    descriptor = json.loads(row["descriptor"])
    meta = descriptor["manifest"]
    if (descriptor["tenant"] != row["tenant"] or meta["name"] != row["name"]
            or meta["version"] != row["version"] or meta != json.loads(row["manifest"])
            or digest(bundle) != descriptor["sha256"]):
        raise ValueError("版本或摘要不符")
    info = dict(version=meta["version"], title=meta["title"], description=meta["description"],
                releaseNotes=descriptor.get("releaseNotes", ""), permissions=meta.get("permissions", {}),
                references=meta.get("references", []) if meta["type"] in DOCUMENTS else [])
    if meta["type"] == "dsh":
        info["dsh"] = meta["dsh"]
    files = archive(bundle)
    if meta["type"] in DOCUMENTS:
        return info, document_text(files, meta["type"]), None
    return info, {path: digest(content) for path, content in files.items()}, executables(bundle)


def compare(left, right):
    before, old, old_modes = snapshot(*left)
    after, new, new_modes = snapshot(*right)
    result = dict(before=before, after=after)
    if old_modes is None:
        if old == new:
            return dict(result, diff="")
        # Bound quadratic line matching. For large inputs, show both complete texts.
        a, b = old.splitlines(keepends=True), new.splitlines(keepends=True)
        if len(a) + len(b) > 4000 or len(a) * len(b) > 2_000_000:
            return dict(result, texts=[old, new])
        lines = islice(unified_diff(a, b), 2, None)
        result["diff"] = "".join(line if line.endswith("\n") else line + "\n\\ 末行无换行符\n" for line in lines)
    else:
        result["files"] = dict(
            added=sorted(new.keys() - old.keys()), removed=sorted(old.keys() - new.keys()),
            changed=sorted(path for path in new.keys() & old.keys() if new[path] != old[path]),
            executableAdded=sorted(new_modes - old_modes), executableRemoved=sorted(old_modes - new_modes),
        )
    return result

#!/usr/bin/env python3
"""Move one directory tree into N balanced path-preserving chunks."""
import os
import shutil
import sys
from pathlib import Path


def entries_under(root):
    entries = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        # os.walk reports symlinks to directories in dirnames; treat them as entries.
        names = list(filenames)
        for name in list(dirnames):
            path = os.path.join(dirpath, name)
            if os.path.islink(path):
                names.append(name)
        for name in names:
            path = os.path.join(dirpath, name)
            try:
                st = os.lstat(path)
            except FileNotFoundError:
                continue
            entries.append((st.st_size, path))
    return entries


def copy_dir_metadata(source, target):
    try:
        st = os.stat(source)
    except FileNotFoundError:
        return
    os.chmod(target, st.st_mode & 0o7777)
    try:
        os.chown(target, st.st_uid, st.st_gid)
    except PermissionError:
        pass


def main():
    root = Path(sys.argv[1])
    out = Path(sys.argv[2])
    chunks = int(sys.argv[3])
    if chunks < 2:
        raise SystemExit("need at least two chunks")
    entries = entries_under(str(root))
    directory_stats = {}
    for dirpath, dirnames, _filenames in os.walk(root, followlinks=False):
        directory_stats[dirpath] = os.stat(dirpath)
    bins = [[] for _ in range(chunks)]
    sizes = [0] * chunks
    for size, path in sorted(entries, reverse=True):
        index = min(range(chunks), key=lambda i: sizes[i])
        bins[index].append(path)
        sizes[index] += size
    for index, paths in enumerate(bins):
        root_part = out / str(index)
        for path in paths:
            rel = os.path.relpath(path, root)
            target = root_part / root.relative_to("/") / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            copy_dir_metadata(os.path.dirname(path), target.parent)
            os.rename(path, target)
    # Whatever remains is the directory skeleton plus anything unusual not
    # classified as a file/symlink. Put it in chunk zero without duplicating
    # file bytes: the files above were moved, not copied.
    skeleton = out / "0" / root.relative_to("/")
    skeleton.parent.mkdir(parents=True, exist_ok=True)
    # Merge the empty directory skeleton into chunk zero. Do not replace the
    # chunk directory: the files assigned to chunk zero already live there.
    shutil.copytree(root, skeleton, symlinks=True, copy_function=shutil.copy2, dirs_exist_ok=True)
    # COPY creates parent directories as root when they first appear in a
    # later chunk. Reapply the source directory metadata everywhere so the
    # repartitioned filesystem is not merely content-equivalent but also
    # metadata-equivalent for verification inputs.
    for source_dir, st in directory_stats.items():
        rel_dir = os.path.relpath(source_dir, root)
        for index in range(chunks):
            target_dir = out / str(index) / root.relative_to("/")
            if rel_dir != ".":
                target_dir = target_dir / rel_dir
            if target_dir.exists() and not target_dir.is_symlink():
                os.chmod(target_dir, st.st_mode & 0o7777)
                try:
                    os.chown(target_dir, st.st_uid, st.st_gid)
                except PermissionError:
                    pass
    for index in range(chunks):
        print(f"chunk {index}: assigned uncompressed bytes {sizes[index]}")


if __name__ == "__main__":
    main()

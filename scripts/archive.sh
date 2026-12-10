# Source this: portable archive extraction. Git for Windows 2.56.1.windows.2 removed unzip, so
# .zip archives fall back to Windows' built-in bsdtar (System32/tar.exe) and then Python.

_extract_zip() {
    local archive=$1 dest=$2
    if command -v unzip > /dev/null 2>&1; then
        unzip -q -o "$archive" -d "$dest"
        return
    fi

    local win_root="${SYSTEMROOT:-${SystemRoot:-}}"
    local win_tar=""
    if [[ -n "$win_root" ]]; then
        if command -v cygpath > /dev/null 2>&1; then
            win_root=$(cygpath -u "$win_root")
        fi
        win_tar="${win_root%/}/System32/tar.exe"
    elif [[ -x /c/Windows/System32/tar.exe ]]; then
        win_tar="/c/Windows/System32/tar.exe"
    fi
    if [[ -n "$win_tar" && -x "$win_tar" ]]; then
        local src=$archive dst=$dest
        if command -v cygpath > /dev/null 2>&1; then
            src=$(cygpath -w "$archive")
            dst=$(cygpath -w "$dest")
        fi
        "$win_tar" -xf "$src" -C "$dst"
        return
    fi

    local py=""
    if command -v python3 > /dev/null 2>&1; then
        py=python3
    elif command -v python > /dev/null 2>&1; then
        py=python
    fi
    if [[ -n "$py" ]]; then
        "$py" -I -c '
import stat, sys, zipfile
archive, dest = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(archive) as zf:
    for info in zf.infolist():
        if stat.S_ISLNK(info.external_attr >> 16):
            sys.exit(f"zip archive contains symlink: {info.filename}")
    zf.extractall(dest)
' "$archive" "$dest"
        return
    fi

    printf 'no tool to extract %s (need unzip, System32/tar.exe or python3)\n' "$archive" >&2
    return 1
}

# extract_archive ARCHIVE DEST: unpack ARCHIVE (.zip or gzipped tar) into DEST.
extract_archive() {
    local archive=$1 dest=$2
    mkdir -p -- "$dest"
    case "$archive" in
        *.zip) _extract_zip "$archive" "$dest" ;;
        *) tar -xzf "$archive" -C "$dest" ;;
    esac
}

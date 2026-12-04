#!/bin/bash

log_message() {
    printf '%s %s\n' "$(date -Is)" "$*" >> "$ERROR_LOG"
}

pdf_pages() {
    local metadata key value rest
    [[ -f "$1" && ! -L "$1" && -s "$1" ]] || return 1
    metadata=$(pdftk "$1" dump_data_utf8 2>> "$ERROR_LOG") || return 1
    while read -r key value rest; do
        if [[ "$key" == NumberOfPages: && "$value" =~ ^[1-9][0-9]*$ ]]; then
            printf '%s\n' "$value"
            return 0
        fi
    done <<< "$metadata"
    return 1
}

archive_format() {
    local signature
    signature=$(od -An -tx1 -N8 -- "$1" | tr -d ' \n') || return 1
    case "$signature" in
        504b0304*|504b0506*|504b0708*) printf 'zip\n' ;;
        526172211a0700*|526172211a070100*) printf 'rar\n' ;;
        *) return 1 ;;
    esac
}

validate_zip_members() {
    # Validate the full member list before an extractor can write any files.
    python3 - "$1" <<'PY'
import pathlib
import re
import stat
import sys
import zipfile

try:
    with zipfile.ZipFile(sys.argv[1]) as archive:
        names = set()
        for member in archive.infolist():
            name = member.filename.replace("\\", "/")
            path = pathlib.PurePosixPath(name)
            mode = member.external_attr >> 16
            if (path.is_absolute() or ".." in path.parts
                    or re.match(r"^[A-Za-z]:", name)
                    or stat.S_ISLNK(mode)
                    or (stat.S_IFMT(mode) and not
                        (stat.S_ISREG(mode) or stat.S_ISDIR(mode)))):
                raise ValueError("Unsafe archive member: " + repr(member.filename))
            normalized = str(path)
            if normalized in names:
                raise ValueError("Duplicate archive member: " + repr(member.filename))
            names.add(normalized)
except (OSError, ValueError, zipfile.BadZipFile) as error:
    print(error, file=sys.stderr)
    sys.exit(1)
PY
}

extract_archive() {
    local input="$1" workdir="$2" format="$3" tool attempt repaired
    if [[ "$format" == zip ]]; then
        validate_zip_members "$input" 2>> "$ERROR_LOG" || return 1
        unzip -tqq "$input" >> "$ERROR_LOG" 2>&1 || return 1
        attempt=$(mktemp -d "$workdir/extract.XXXXXX") || return 1
        unzip -qq -o "$input" -d "$attempt" >> "$ERROR_LOG" 2>&1 || return 1
        printf '%s\n' "$attempt"
        return 0
    fi

    # A fresh directory per fallback prevents partial extractions mixing pages.
    for tool in unrar rar unar 7z; do
        command -v "$tool" >/dev/null 2>&1 || continue
        attempt=$(mktemp -d "$workdir/extract.XXXXXX") || return 1
        case "$tool" in
            unrar|rar)
                if "$tool" x -cfg- -idq -p- -o+ -ol- "$input" "$attempt/" \
                        </dev/null >> "$ERROR_LOG" 2>&1; then
                    printf '%s\n' "$attempt"
                    return 0
                fi
                ;;
            unar)
                if unar -D -f -nr -k skip -p '' -o "$attempt" "$input" \
                        </dev/null >> "$ERROR_LOG" 2>&1; then
                    printf '%s\n' "$attempt"
                    return 0
                fi
                ;;
            7z)
                if 7z x -y -bd -p -o"$attempt" "$input" \
                        </dev/null >> "$ERROR_LOG" 2>&1; then
                    printf '%s\n' "$attempt"
                    return 0
                fi
                ;;
        esac
    done

    # Repair only a private copy, after normal extraction attempts have failed.
    if command -v rar >/dev/null 2>&1; then
        attempt=$(mktemp -d "$workdir/repair.XXXXXX") || return 1
        cp -- "$input" "$attempt/input.cbr" || return 1
        (cd "$attempt" && rar r -idq -y input.cbr) >> "$ERROR_LOG" 2>&1 || true
        for repaired in "$attempt/rebuilt.input.cbr" "$attempt/fixed.input.cbr"; do
            [[ -f "$repaired" ]] || continue
            if rar x -cfg- -idq -p- -o+ -ol- "$repaired" "$attempt/" \
                    </dev/null >> "$ERROR_LOG" 2>&1; then
                rm -f -- "$attempt/input.cbr" "$repaired"
                printf '%s\n' "$attempt"
                return 0
            fi
        done
    fi
    return 1
}

worker_cleanup() {
    # These paths are assigned only from successful mktemp calls in this worker.
    [[ -z "$partial_pdf" ]] || rm -f -- "$partial_pdf"
    [[ -z "$workdir" ]] || rm -rf -- "$workdir"
    rm -f -- "$ACC_RUN_DIR/partials/$sequence"
    printf '%s\n' "$status" > "$ACC_RUN_DIR/results/$sequence"
}

process_file() (
    local input="$1" sequence="$2" workdir='' partial_pdf='' status=failed
    local input_dir input_display output digest format extracted image mime extension pages converted
    local output_lock output_mode
    local -a images=()
    ERROR_LOG="$ACC_RUN_DIR/logs/$sequence.log"
    trap worker_cleanup EXIT
    trap 'exit 130' INT TERM HUP

    input_dir=${input%/*}
    output="${input%.*}.pdf"
    digest=$(printf '%s' "$output" | sha256sum)
    digest=${digest%% *}
    printf -v input_display '%q' "$input"
    log_message "Processing: $input_display"
    if [[ -e "$ACC_RUN_DIR/conflicts/$digest" ]]; then
        log_message 'ERROR: Multiple archives have the same PDF output path.'
        return 1
    fi
    if [[ -L "$output" || ( -e "$output" && ! -f "$output" ) ]]; then
        log_message 'ERROR: Output is a symbolic link or a nonregular file.'
        return 1
    fi

    # Lock the directory inode, avoiding persistent lockfiles and unlink races.
    exec {output_lock}< "$input_dir" || return 1
    flock -x "$output_lock" || return 1
    if pdf_pages "$output" >/dev/null; then
        status=skipped
        log_message 'Skipped: existing PDF is valid.'
        return 0
    fi
    flock -u "$output_lock"

    format=$(archive_format "$input") || {
        log_message 'ERROR: Unsupported or corrupt archive signature.'
        return 1
    }
    workdir=$(mktemp -d "$ACC_RUN_DIR/work.XXXXXX") || return 1
    extracted=$(extract_archive "$input" "$workdir" "$format") || {
        log_message 'ERROR: Archive extraction failed.'
        return 1
    }
    if [[ -n $(find "$extracted" -type l -print -quit) ]]; then
        log_message 'ERROR: Extracted symbolic links are not supported.'
        return 1
    fi
    while IFS= read -r -d '' image; do
        extension=${image##*.}
        mime=$(file --brief --mime-type -- "$image") || return 1
        case "${extension,,}" in
            jpg|jpeg|png|webp|gif|bmp|tif|tiff|jp2|jpx|jpf|pnm|ppm|pgm|pbm)
                images+=("$image") ;;
            *) [[ "$mime" != image/* ]] || images+=("$image") ;;
        esac
    done < <(find "$extracted" -type f ! -name '._*' ! -path '*/__MACOSX/*' \
        -print0 | LC_ALL=C sort -zV)
    if [[ ${#images[@]} -eq 0 ]]; then
        log_message 'ERROR: No raster image pages found.'
        return 1
    fi

    if [[ -n "$ACC_JPEG_QUALITY" ]]; then
        for converted in "${!images[@]}"; do
            image="$workdir/page.$converted.jpg"
            if ! convert "${images[$converted]}[0]" -background white \
                    -alpha remove -alpha off -quality "$ACC_JPEG_QUALITY" "$image" \
                    >> "$ERROR_LOG" 2>&1; then
                log_message 'ERROR: Image conversion failed.'
                return 1
            fi
            images[$converted]="$image"
        done
    fi
    printf '%s\0' "${images[@]}" > "$workdir/images.list" || return 1
    partial_pdf=$(mktemp "$input_dir/.advanced-comics-converter.XXXXXX.pdf") || return 1
    printf '%s\0' "$partial_pdf" > "$ACC_RUN_DIR/partials/$sequence" || return 1
    if ! img2pdf --first-frame-only --from-file "$workdir/images.list" \
            -o "$partial_pdf" >> "$ERROR_LOG" 2>&1; then
        log_message 'ERROR: img2pdf failed; output was not published.'
        return 1
    fi
    pages=$(pdf_pages "$partial_pdf") || {
        log_message 'ERROR: Generated PDF is invalid.'
        return 1
    }
    if [[ "$pages" -ne ${#images[@]} ]]; then
        log_message "ERROR: Expected ${#images[@]} pages, generated $pages."
        return 1
    fi

    flock -x "$output_lock" || return 1
    # A concurrent invocation may have published a valid PDF while we worked.
    if pdf_pages "$output" >/dev/null; then
        status=skipped
        log_message 'Skipped: another conversion already published a valid PDF.'
        return 0
    fi
    if [[ -L "$output" || ( -e "$output" && ! -f "$output" ) ]]; then
        log_message 'ERROR: Output path changed during conversion.'
        return 1
    fi
    printf -v output_mode '%03o' "$((0666 & ~$(umask)))"
    chmod "$output_mode" "$partial_pdf" || return 1
    mv -fT -- "$partial_pdf" "$output" || return 1
    partial_pdf=''
    status=converted
    log_message "SUCCESS: Converted $pages pages."
)

#!/bin/bash

VERSION=2.1.0
SCRIPT_DIR=${BASH_SOURCE[0]%/*}
[[ "$SCRIPT_DIR" != "${BASH_SOURCE[0]}" ]] || SCRIPT_DIR=.
# A terminal slash protects literal trailing newlines from command substitution.
SCRIPT_DIR=$(cd -P -- "$SCRIPT_DIR" && printf '%s/' "$PWD") || exit 1
SCRIPT_DIR=${SCRIPT_DIR%/}
SCRIPT_PATH="$SCRIPT_DIR/advanced-comics-converter.sh"
source "$SCRIPT_DIR/lib.sh" || exit 1

usage() {
    cat <<'HELP'
Usage: advanced-comics-converter [options]

Without --directory, select a folder using Zenity.
  --directory DIR       Convert recursively without opening GUI dialogs.
  --jobs N              Number of concurrent archives (default: 80% of CPUs).
  --log-file FILE       Log path (default: ./comics_converter_errors.log).
  --jpeg-quality 1..100  Reencode pages as JPEG; default preserves image quality.
  --help                Show this help.
  --version             Print version.

Archives are never renamed. Valid existing PDFs are skipped; invalid PDFs are
replaced only after a complete conversion. Exit codes: 0 success, 1 failure,
2 invalid arguments, 130 cancelled.
HELP
}

stop_conversion() {
    local attempt
    [[ -n "$PARALLEL_PID" ]] || return 0
    kill -TERM -- "-$PARALLEL_PID" 2>/dev/null || true
    for ((attempt=0; attempt<20; attempt++)); do
        kill -0 -- "-$PARALLEL_PID" 2>/dev/null || break
        sleep 0.1
    done
    kill -KILL -- "-$PARALLEL_PID" 2>/dev/null || true
    wait "$PARALLEL_PID" 2>/dev/null || true
    PARALLEL_PID=''
}

merge_logs() {
    local logfile
    [[ -n "$RUN_DIR" && "$LOGS_MERGED" -eq 0 ]] || return 0
    for logfile in "$RUN_DIR"/logs/*.log; do
        [[ -f "$logfile" ]] || continue
        cat -- "$logfile" >> "$ERROR_LOG"
    done
    LOGS_MERGED=1
}

cleanup_main() {
    local registry partial
    stop_conversion
    if [[ -n "$RUN_DIR" ]]; then
        touch "$RUN_DIR/done"
        if [[ -n "$GUI_PID" ]]; then
            kill "$GUI_PID" 2>/dev/null || true
            wait "$GUI_PID" 2>/dev/null || true
        fi
        merge_logs
        # SIGKILL cannot run worker traps. The supervisor also owns this registry.
        for registry in "$RUN_DIR"/partials/*; do
            [[ -f "$registry" ]] || continue
            while IFS= read -r -d '' partial; do
                rm -f -- "$partial"
            done < "$registry"
        done
        rm -rf -- "$RUN_DIR"
    fi
}

progress_stream() {
    local completed percentage
    while [[ ! -e "$RUN_DIR/done" ]]; do
        completed=$(find "$RUN_DIR/results" -type f -printf '. ' | wc -w)
        percentage=$((completed * 100 / TOTAL_FILES))
        # Automatic close must wait until the supervisor has checked worker exits.
        [[ "$percentage" -lt 100 ]] || percentage=99
        printf '%s\n# Processed %s of %s archives\n' "$percentage" "$completed" "$TOTAL_FILES"
        sleep 0.2
    done
    printf '100\n# Conversion completed\n'
}

main() {
    local directory='' jobs='80%' logfile='./comics_converter_errors.log' quality=''
    local gui=1 option command input output digest parallel_rc=0 gui_rc=0 result state
    local converted=0 skipped=0 failed=0 summary selected invocation_dir
    local -A output_counts=()
    RUN_DIR=''
    PARALLEL_PID=''
    GUI_PID=''
    LOGS_MERGED=0
    CANCELLED=0
    while [[ "$#" -gt 0 ]]; do
        option="$1"
        case "$option" in
            --help|-h) usage; return 0 ;;
            --version) printf '%s\n' "$VERSION"; return 0 ;;
            --directory|--jobs|--log-file|--jpeg-quality)
                if [[ "$#" -lt 2 || -z "$2" ]]; then
                    printf 'Missing value for %s\n' "$option" >&2
                    return 2
                fi
                case "$option" in
                    --directory) directory="$2"; gui=0 ;;
                    --jobs)
                        [[ "$2" =~ ^[1-9][0-9]*$ ]] || {
                            printf 'Jobs must be a positive integer.\n' >&2; return 2;
                        }
                        jobs="$2" ;;
                    --log-file) logfile="$2" ;;
                    --jpeg-quality)
                        [[ "$2" =~ ^([1-9][0-9]?|100)$ ]] || {
                            printf 'JPEG quality must be between 1 and 100.\n' >&2; return 2;
                        }
                        quality="$2" ;;
                esac
                shift 2 ;;
            *) printf 'Unknown option: %s\n' "$option" >&2; usage >&2; return 2 ;;
        esac
    done

    for command in img2pdf pdftk unzip file python3 parallel flock setsid od sha256sum; do
        command -v "$command" >/dev/null 2>&1 || {
            printf 'Required command is missing: %s\n' "$command" >&2
            return 1
        }
    done
    if [[ -n "$quality" ]] && ! command -v convert >/dev/null 2>&1; then
        printf 'JPEG conversion requires ImageMagick (convert).\n' >&2
        return 1
    fi
    if [[ "$gui" -eq 1 ]]; then
        command -v zenity >/dev/null 2>&1 || {
            printf 'Zenity is missing. Use --directory for headless conversion.\n' >&2
            return 1
        }
        directory=$(zenity --file-selection --directory \
            --title='Select folder containing CBZ/CBR files'; \
            selected_rc=$?; printf '.'; exit "$selected_rc") || return 130
        directory=${directory%.}
        directory=${directory%$'\n'}
        [[ -n "$directory" ]] || return 130
    fi
    selected=$(cd -P -- "$directory" && printf '%s/' "$PWD") || {
        printf 'Cannot access selected directory: %s\n' "$directory" >&2
        return 1
    }
    directory=${selected%/}
    invocation_dir=$(cd -P . && printf '%s/' "$PWD") || return 1
    case "$logfile" in
        /*) ERROR_LOG="$logfile" ;;
        *) ERROR_LOG="${invocation_dir%/}/$logfile" ;;
    esac
    if [[ -L "$ERROR_LOG" ]] || ! touch -- "$ERROR_LOG"; then
        printf 'Cannot safely write logfile: %s\n' "$ERROR_LOG" >&2
        return 1
    fi
    printf -v selected '%q' "$directory"
    log_message "Starting version $VERSION; directory=$selected"
    RUN_DIR=$(mktemp -d "${TMPDIR:-/tmp}/advanced-comics-converter.XXXXXX") || return 1
    trap cleanup_main EXIT
    trap 'CANCELLED=1' INT TERM HUP
    mkdir "$RUN_DIR/results" "$RUN_DIR/logs" "$RUN_DIR/conflicts" "$RUN_DIR/partials" || return 1
    if ! find "$directory" -type f \( -iname '*.cbz' -o -iname '*.cbr' \) \
            -print0 > "$RUN_DIR/inputs" 2>> "$ERROR_LOG"; then
        log_message 'ERROR: Directory scan failed.'
        return 1
    fi
    TOTAL_FILES=0
    while IFS= read -r -d '' input; do
        output="${input%.*}.pdf"
        digest=$(printf '%s' "$output" | sha256sum)
        digest=${digest%% *}
        output_counts[$digest]=$(( ${output_counts[$digest]:-0} + 1 ))
        if [[ "${output_counts[$digest]}" -gt 1 ]]; then
            touch "$RUN_DIR/conflicts/$digest"
        fi
        TOTAL_FILES=$((TOTAL_FILES + 1))
    done < "$RUN_DIR/inputs"
    export ACC_RUN_DIR="$RUN_DIR" ACC_JPEG_QUALITY="$quality"
    export MAGICK_THREAD_LIMIT="${MAGICK_THREAD_LIMIT:-1}"
    if [[ "$TOTAL_FILES" -gt 0 && "$CANCELLED" -eq 0 ]]; then
        # A separate session gives cancellation a process group owned by this run.
        SHELL="$BASH" setsid parallel --null --jobs "$jobs" \
            --joblog "$RUN_DIR/jobs.tsv" \
            "$BASH" "$SCRIPT_PATH" --worker '{}' '{#}' \
            < "$RUN_DIR/inputs" >> "$ERROR_LOG" 2>&1 &
        PARALLEL_PID=$!
        if [[ "$gui" -eq 1 ]]; then
            progress_stream | zenity --progress --title='Conversion' \
                --text='Starting conversion...' --percentage=0 --auto-close \
                >> "$ERROR_LOG" 2>&1 &
            GUI_PID=$!
        fi
        while kill -0 "$PARALLEL_PID" 2>/dev/null && [[ "$CANCELLED" -eq 0 ]]; do
            if [[ -n "$GUI_PID" ]] && ! kill -0 "$GUI_PID" 2>/dev/null; then
                wait "$GUI_PID" || gui_rc=$?
                GUI_PID=''
                [[ "$gui_rc" -eq 0 ]] || CANCELLED=1
            fi
            sleep 0.1
        done
        if [[ "$CANCELLED" -eq 1 ]]; then
            stop_conversion
        else
            wait "$PARALLEL_PID" || parallel_rc=$?
            PARALLEL_PID=''
        fi
        touch "$RUN_DIR/done"
        if [[ -n "$GUI_PID" ]]; then
            wait "$GUI_PID" || gui_rc=$?
            GUI_PID=''
            [[ "$gui_rc" -eq 0 ]] || CANCELLED=1
        fi
    fi
    merge_logs
    for result in "$RUN_DIR"/results/*; do
        [[ -f "$result" ]] || continue
        read -r state < "$result"
        case "$state" in
            converted) converted=$((converted + 1)) ;;
            skipped) skipped=$((skipped + 1)) ;;
            *) failed=$((failed + 1)) ;;
        esac
    done
    failed=$((TOTAL_FILES - converted - skipped))
    printf -v summary 'Converted files: %s\nSkipped files: %s\nFailed files: %s' \
        "$converted" "$skipped" "$failed"
    printf '%s\n' "$summary"
    log_message "$summary"
    if [[ "$CANCELLED" -eq 1 ]]; then
        log_message 'Cancelled: conversion workers stopped.'
        return 130
    fi
    if [[ "$gui" -eq 1 ]]; then
        zenity --info --title='Conversion completed' \
            --text="$summary\n\nLog: $ERROR_LOG" --width=500 2>> "$ERROR_LOG" || true
    fi
    [[ "$failed" -eq 0 && "$parallel_rc" -eq 0 ]]
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    if [[ "${1:-}" == --worker ]]; then
        if [[ "$#" -ne 3 || ! "$3" =~ ^[1-9][0-9]*$ ||
              ! -d "${ACC_RUN_DIR:-}/results" || ! -d "${ACC_RUN_DIR:-}/logs" ||
              ! -d "${ACC_RUN_DIR:-}/partials" ]]; then
            printf 'Invalid worker invocation.\n' >&2
            exit 2
        fi
        process_file "$2" "$3"
    else
        main "$@"
    fi
fi

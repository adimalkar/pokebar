/*
 * pokecycle.c - Ultra-lightweight in-memory frame cycler for PokeBar
 * Author: Aditya Malkar (https://github.com/adimalkar)
 * License: MIT
 *
 * Runs in ~0.2ms with zero disk I/O using /dev/shm.
 */

#define _POSIX_C_SOURCE 200809L

#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>

#ifndef PATH_MAX
#define PATH_MAX 4096
#endif

#define DEFAULT_SHM "/dev/shm/pokebar_idx"
#define FALLBACK_TMP "/tmp/pokebar_idx"
#define DEFAULT_FRAME_COUNT 4
#define MAX_DISCOVERED_FRAMES 4096

static void strip_trailing_slashes(char *path) {
    size_t len = strlen(path);
    while (len > 1 && path[len - 1] == '/') {
        path[--len] = '\0';
    }
}

static void format_subpath(char *buf, size_t buf_size, const char *base_dir, const char *suffix) {
    char base[PATH_MAX];
    snprintf(base, sizeof(base), "%s", base_dir);
    strip_trailing_slashes(base);
    const char *prefix = (strcmp(base, "/") == 0) ? "" : base;
    size_t suffix_len = strlen(suffix);
    int max_prefix = (buf_size > suffix_len + 1) ? (int)(buf_size - suffix_len - 1) : 0;
    snprintf(buf, buf_size, "%.*s%s", max_prefix, prefix, suffix);
}

static void resolve_current_dir(char *buf, size_t buf_size) {
    const char *custom_dir = getenv("POKEBAR_CURRENT_DIR");
    const char *pokebar_dir = getenv("POKEBAR_DIR");
    const char *home = getenv("HOME");
    if (!home || !home[0]) {
        home = "/tmp";
    }

    if (custom_dir && custom_dir[0]) {
        snprintf(buf, buf_size, "%s", custom_dir);
    } else if (pokebar_dir && pokebar_dir[0]) {
        format_subpath(buf, buf_size, pokebar_dir, "/current");
    } else {
        format_subpath(buf, buf_size, home, "/.config/pokebar/current");
    }
    strip_trailing_slashes(buf);
}

static int read_total_frames(const char *current_dir) {
    const char *dir_prefix = (strcmp(current_dir, "/") == 0) ? "" : current_dir;
    char meta_path[PATH_MAX + 32];
    snprintf(meta_path, sizeof(meta_path), "%s/meta.txt", dir_prefix);

    int total_frames = 0;
    FILE *mf = fopen(meta_path, "r");
    if (mf) {
        if (fscanf(mf, "%d", &total_frames) != 1 || total_frames <= 0) {
            total_frames = 0;
        }
        fclose(mf);
    }
    if (total_frames > 0) {
        return total_frames;
    }

    /* Fall back to counting contiguous frame_N.png files when meta.txt is missing/invalid */
    char frame_path[PATH_MAX + 32];
    int counted = 0;
    while (counted < MAX_DISCOVERED_FRAMES) {
        snprintf(frame_path, sizeof(frame_path), "%s/frame_%d.png", dir_prefix, counted);
        if (access(frame_path, F_OK) != 0) {
            break;
        }
        counted++;
    }
    return counted > 0 ? counted : DEFAULT_FRAME_COUNT;
}

static const char *resolve_state_file(int *is_custom_out) {
    const char *custom_state = getenv("POKEBAR_STATE_FILE");
    if (custom_state && custom_state[0]) {
        *is_custom_out = 1;
        return custom_state;
    }
    *is_custom_out = 0;

    struct stat st;
    if (stat("/dev/shm", &st) == 0 && S_ISDIR(st.st_mode) && access("/dev/shm", W_OK | X_OK) == 0) {
        return DEFAULT_SHM;
    }
    return FALLBACK_TMP;
}

int main(void) {
    char current_dir[PATH_MAX];
    resolve_current_dir(current_dir, sizeof(current_dir));

    int total_frames = read_total_frames(current_dir);

    int is_custom_state = 0;
    const char *state_file = resolve_state_file(&is_custom_state);

    /* Read current frame index, output it, and advance for the next tick */
    int idx = 0;
    FILE *sf = fopen(state_file, "r+");
    if (!sf) {
        sf = fopen(state_file, "w+");
    }
    if (!sf && !is_custom_state && strcmp(state_file, FALLBACK_TMP) != 0) {
        state_file = FALLBACK_TMP;
        sf = fopen(state_file, "r+");
        if (!sf) {
            sf = fopen(state_file, "w+");
        }
    }
    if (sf) {
        if (fscanf(sf, "%d", &idx) != 1 || idx < 0) {
            idx = 0;
        }
        idx %= total_frames;
        int next_idx = (idx + 1) % total_frames;
        rewind(sf);
        if (fprintf(sf, "%d\n", next_idx) > 0) {
            fflush(sf);
            long pos = ftell(sf);
            if (pos >= 0) {
                if (ftruncate(fileno(sf), (off_t)pos) != 0) {
                    /* Best-effort truncation; newline terminates fscanf */
                }
            }
        }
        fclose(sf);
    }

    const char *dir_prefix = (strcmp(current_dir, "/") == 0) ? "" : current_dir;
    printf("%s/frame_%d.png\n", dir_prefix, idx);
    return 0;
}

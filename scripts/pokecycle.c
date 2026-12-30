/*
 * pokecycle.c - Ultra-lightweight in-memory frame cycler for PokeBar
 * Author: Aditya Malkar (https://github.com/adimalkar)
 * License: MIT
 *
 * Runs in ~0.2ms with zero disk I/O using /dev/shm.
 */

#define _POSIX_C_SOURCE 200809L

#include <errno.h>
#include <fcntl.h>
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

static int parse_nonneg_int(const char *str, int *out) {
    if (!str) {
        return 0;
    }
    const char *p = str;
    while (*p == ' ' || *p == '\t') {
        p++;
    }
    if (*p < '0' || *p > '9') {
        return 0;
    }
    char *end = NULL;
    errno = 0;
    long val = strtol(p, &end, 10);
    if (end == p || errno == ERANGE || val < 0 || val > INT_MAX) {
        return 0;
    }
    while (*end == ' ' || *end == '\t') {
        end++;
    }
    if (*end == '\r') {
        end++;
    }
    if (*end != '\0' && *end != '\n') {
        return 0;
    }
    *out = (int)val;
    return 1;
}

static void lock_state_fd(int fd) {
    struct flock fl;
    memset(&fl, 0, sizeof(fl));
    fl.l_type = F_WRLCK;
    fl.l_whence = SEEK_SET;
    fl.l_start = 0;
    fl.l_len = 0;
    while (fcntl(fd, F_SETLKW, &fl) == -1) {
        if (errno == EINTR) {
            continue;
        }
        break;
    }
}

static int read_total_frames(const char *current_dir) {
    const char *dir_prefix = (strcmp(current_dir, "/") == 0) ? "" : current_dir;
    char meta_path[PATH_MAX + 32];
    snprintf(meta_path, sizeof(meta_path), "%s/meta.txt", dir_prefix);

    int total_frames = 0;
    FILE *mf = fopen(meta_path, "r");
    if (mf) {
        char buf[64];
        size_t nread = fread(buf, 1, sizeof(buf) - 1, mf);
        if (nread > 0) {
            buf[nread] = '\0';
            char *nl = memchr(buf, '\n', nread);
            size_t line_len = nl ? (size_t)(nl - buf) : nread;
            int parsed = 0;
            if (memchr(buf, '\0', line_len) == NULL &&
                parse_nonneg_int(buf, &parsed) && parsed > 0) {
                total_frames = parsed;
            }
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

    /* Read current frame index under an exclusive lock, output it, and advance */
    int idx = 0;
    int fd = open(state_file, O_RDWR | O_CREAT, 0644);
    if (fd < 0 && !is_custom_state && strcmp(state_file, FALLBACK_TMP) != 0) {
        state_file = FALLBACK_TMP;
        fd = open(state_file, O_RDWR | O_CREAT, 0644);
    }
    if (fd >= 0) {
        lock_state_fd(fd);

        char buf[64];
        ssize_t nread;
        do {
            nread = pread(fd, buf, sizeof(buf) - 1, 0);
        } while (nread < 0 && errno == EINTR);
        if (nread > 0) {
            buf[nread] = '\0';
            char *nl = memchr(buf, '\n', (size_t)nread);
            size_t line_len = nl ? (size_t)(nl - buf) : (size_t)nread;
            if (memchr(buf, '\0', line_len) != NULL || !parse_nonneg_int(buf, &idx)) {
                idx = 0;
            }
        }

        idx %= total_frames;
        int next_idx = (idx + 1) % total_frames;

        char out_buf[32];
        int out_len = snprintf(out_buf, sizeof(out_buf), "%d\n", next_idx);
        if (out_len > 0 && (size_t)out_len < sizeof(out_buf) && lseek(fd, 0, SEEK_SET) == 0) {
            ssize_t written = 0;
            while (written < out_len) {
                ssize_t w = write(fd, out_buf + written, (size_t)(out_len - written));
                if (w < 0) {
                    if (errno == EINTR) {
                        continue;
                    }
                    break;
                }
                written += w;
            }
            if (written == out_len) {
                if (ftruncate(fd, (off_t)out_len) != 0) {
                    /* Best-effort truncation; newline terminates parse */
                }
            }
        }
        close(fd);
    }

    const char *dir_prefix = (strcmp(current_dir, "/") == 0) ? "" : current_dir;
    printf("%s/frame_%d.png\n", dir_prefix, idx);
    return 0;
}

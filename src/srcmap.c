/* Ark C Compiler - srcmap
 * The buffer-line -> (file, source line) map.  See srcmap.h for why.
 */
#include "srcmap.h"
#include "memory.h"
#include "arkcc_config.h"

#if ARKCC_FEATURE_LINE_MAP

typedef struct {
    int         offset;    /* byte offset in the preprocessed buffer */
    int         out_line;  /* 1-based line it became (filled by finish) */
    const char *file;      /* interned name */
    int         line;      /* 1-based line inside that file */
} SrcEnt;

enum {
    SRCMAP_COLLECTING = 0,  /* notes are being accepted */
    SRCMAP_READY,           /* finished, offsets already turned into lines */
    SRCMAP_UNUSABLE         /* overflow or pool rewind: never translate */
};

static SrcEnt g_ent[ARKCC_SRCMAP_MAX];
static int    g_n;
static int    g_state = SRCMAP_COLLECTING;
static int    g_gen = -1;      /* pool generation the interned names belong to */

/* Interned file names.  Kept in a small static table so the map does not have
 * to walk every entry to compare a name; the strings themselves live in the
 * memory pool. */
#define SRCMAP_NAMES 64
static const char *g_names[SRCMAP_NAMES];
static int         g_name_n;

void srcmap_reset(void) {
    g_n      = 0;
    g_state  = SRCMAP_COLLECTING;
    g_name_n = 0;
    g_gen    = mem_pool_generation();
}

/* The pool is rewound between translation units.  If somebody kept using the
 * map across that (a stale buffer, a second TU without a reset), the interned
 * names now address somebody else's bytes, so the map stops answering instead
 * of answering with garbage. */
static int map_alive(void) {
    int gen;
    if (!ARKCC_FEATURE_LINE_MAP) return 0;
    gen = mem_pool_generation();
    if (g_gen != gen) { g_state = SRCMAP_UNUSABLE; return 0; }
    return g_state != SRCMAP_UNUSABLE;
}

const char *srcmap_intern(const char *name) {
    int i;
    if (!name) return 0;
    if (!map_alive()) return name;
    for (i = 0; i < g_name_n; i++)
        if (ark_streq(g_names[i], name)) return g_names[i];
    if (g_name_n >= SRCMAP_NAMES) {
        /* Too many distinct names: the entry would be recorded with a pointer
         * that dies with the caller's buffer, so record nothing instead. */
        return 0;
    }
    g_names[g_name_n] = mem_strdup(name);
    return g_names[g_name_n++];
}

void srcmap_note(int offset, const char *file, int line) {
    SrcEnt *e;

    if (!file || line <= 0) return;
    if (!map_alive() || g_state != SRCMAP_COLLECTING) return;

    if (g_n > 0) {
        e = &g_ent[g_n - 1];
        /* The same output position named again: the earlier line produced no
         * text at all (a directive, an inactive branch), so the later one is
         * the line whose text really starts here.  Replace, never append: a
         * duplicate offset would make the search below ambiguous. */
        if (e->offset == offset) {
            e->file = file;
            e->line = line;
            return;
        }
        /* Consecutive lines of the same file are one-to-one with consecutive
         * output lines (every source line ends in a newline that is copied or
         * re-emitted), so the previous entry already covers this one. */
        if (e->file == file && e->line + 1 == line) return;
    }
    if (g_n >= ARKCC_SRCMAP_MAX) {
        g_state = SRCMAP_UNUSABLE;
        g_n = 0;
        return;
    }
    e = &g_ent[g_n++];
    e->offset   = offset;
    e->out_line = 0;
    e->file     = file;
    e->line     = line;
}

void srcmap_finish(const char *text) {
    int i, cur = 1, scan = 0;

    if (g_state == SRCMAP_UNUSABLE) return;
    if (!map_alive()) { g_state = SRCMAP_UNUSABLE; g_n = 0; return; }
    /* Entries are recorded in output order, so one pass over the buffer turns
     * all of the offsets into line numbers. */
    for (i = 0; i < g_n; i++) {
        while (scan < g_ent[i].offset && text[scan]) {
            if (text[scan] == '\n') cur++;
            scan++;
        }
        if (scan < g_ent[i].offset) {
            /* The buffer ended before an entry: the offsets and the text do not
             * belong together, so nothing in this map can be trusted. */
            g_state = SRCMAP_UNUSABLE;
            g_n = 0;
            return;
        }
        g_ent[i].out_line = cur;
    }
    g_state = SRCMAP_READY;
}

int srcmap_active(void) {
    if (g_state != SRCMAP_READY) return 0;
    return map_alive();
}

int srcmap_resolve(int out_line, const char **file, int *line) {
    int lo, hi, best;

    if (out_line <= 0 || !srcmap_active()) return 0;
    /* Last entry whose output line is <= the one asked about. */
    lo = 0;
    hi = g_n - 1;
    best = -1;
    while (lo <= hi) {
        int mid = (lo + hi) / 2;
        if (g_ent[mid].out_line <= out_line) { best = mid; lo = mid + 1; }
        else                                  hi = mid - 1;
    }
    if (best < 0) return 0;
    if (file) *file = g_ent[best].file;
    if (line) *line = g_ent[best].line + (out_line - g_ent[best].out_line);
    return 1;
}

int srcmap_count(void) { return g_n; }

#else /* !ARKCC_FEATURE_LINE_MAP */

void srcmap_reset(void) {}
const char *srcmap_intern(const char *name) { return name; }
void srcmap_note(int offset, const char *file, int line) { (void)offset; (void)file; (void)line; }
void srcmap_finish(const char *text) { (void)text; }
int  srcmap_active(void) { return 0; }
int  srcmap_resolve(int out_line, const char **file, int *line) {
    (void)out_line; (void)file; (void)line; return 0;
}
int  srcmap_count(void) { return 0; }

#endif /* ARKCC_FEATURE_LINE_MAP */

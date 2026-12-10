/* Ark C Compiler - srcmap.h
 * "Which source file and line produced this line of the preprocessed text?"
 *
 * Why this exists
 * ---------------
 * The preprocessor concatenates the translation unit with every header it
 * includes and drops the lines of an `#if 0` region, so the text the lexer
 * reads has line numbers of its own.  A diagnostic reported against that text
 * therefore named a line the user cannot find: a 3-line header included on
 * line 1 made an error on line 3 of the source print as "line 6", and an error
 * inside the header printed the *main* file name with a number that belongs to
 * nobody's file.
 *
 * The map is the answer to that question, recorded while the output is
 * produced and consulted when a diagnostic is printed.  It deliberately does
 * NOT change what the lexer counts: Token.line keeps meaning "line of the
 * preprocessed buffer", so the `.loc` directives and every object byte stay
 * exactly what they were.  Only the *presentation* of a position moves to the
 * file and line the user wrote.
 *
 * Contract
 * --------
 *   1. The preprocessor records a transition outside the text, not inside it:
 *      no `#line` marker reaches the buffer the lexer reads, so nothing about
 *      the code path changes ("off is off" for every other stage).
 *   2. A transition is only recorded where the output stands at the start of a
 *      line, so line numbers of the buffer and of the map can be compared.
 *   3. If the map cannot be built (it ran out of entries, or the memory pool
 *      was rewound under it) it says so and every consumer falls back to the
 *      old buffer-relative numbering.  A partial map is never used: half-correct
 *      positions are worse than the honest old ones.
 */
#ifndef ARK_SRCMAP_H
#define ARK_SRCMAP_H

#include "common.h"

/* How many transitions to remember.  A transition is recorded only when the
 * file changes or the source line is not the previous one plus one, so a
 * normal translation unit needs one per #include plus one per #if 0 run --
 * hundreds, not thousands.  Overflow disables the whole map (rule 3). */
#ifndef ARKCC_SRCMAP_MAX
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_SRCMAP_MAX   128
# else
#   define ARKCC_SRCMAP_MAX   4096
# endif
#endif

/* Forget everything.  Called per translation unit (from preproc_reset). */
void srcmap_reset(void);

/* Intern a file name so the map can compare names by pointer.  The copy lives
 * in the memory pool, so it is valid for as long as the pool is. */
const char *srcmap_intern(const char *name);

/* Record that the text of source line `line` of `file` starts at byte `offset`
 * of the preprocessed buffer.  `file` must come from srcmap_intern. */
void srcmap_note(int offset, const char *file, int line);

/* Turn the recorded byte offsets into 1-based buffer line numbers by scanning
 * `text` (the finished preprocessed buffer) once. */
void srcmap_finish(const char *text);

/* Non-zero when the map is complete and can be trusted. */
int  srcmap_active(void);

/* Map a 1-based line of the preprocessed buffer to the source position that
 * produced it.  Returns 1 and fills file/line on success, 0 when the position
 * is unknown (no entry at or before it, or the map is unusable). */
int  srcmap_resolve(int out_line, const char **file, int *line);

/* Number of transitions recorded (for diagnostics about the map itself). */
int  srcmap_count(void);

#endif /* ARK_SRCMAP_H */

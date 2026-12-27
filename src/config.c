/* Ark C Compiler - config
 * Runtime configuration: merge defaults / config file / command-line switches into g_config.
 *
 * Priority: command-line > config file > compile-time defaults (ARKCC_FEATURE_*).
 *   - config_init            : fill g_config with macro defaults.
 *   - config_load_file(path) : parse INI-style arkcc.cfg, override defaults.
 *   - config_apply_args      : scan argv for -O/-g/-fxxx/-fno-xxx,
 *                              override file settings (highest priority).
 */
#include <string.h>

#include "config.h"
#include "platform.h"
#include "flash_fs.h"
#include "diag.h"
#include "pipeline.h"

ArkccConfig g_config;

/* Convert string value ("0"/"1"/"true"/"false" etc.) to int 0/1.
 * Returns 0 on parse failure. */
static int parse_bool(const char *s) {
    if (!s || !*s) return 0;
    if (s[0] == '0' && s[1] == 0) return 0;
    if (s[0] == '1' && s[1] == 0) return 1;
    if ((s[0] == 't' || s[0] == 'T') &&
        (s[1] == 'r' || s[1] == 'R') &&
        (s[2] == 'u' || s[2] == 'U') &&
        (s[3] == 'e' || s[3] == 'E') &&
        s[4] == 0) return 1;
    if ((s[0] == 'f' || s[0] == 'F') &&
        (s[1] == 'a' || s[1] == 'A') &&
        (s[2] == 'l' || s[2] == 'L') &&
        (s[3] == 's' || s[3] == 'S') &&
        (s[4] == 'e' || s[4] == 'E') &&
        s[5] == 0) return 0;
    /* Non-zero digits are treated as true */
    if (s[0] >= '0' && s[0] <= '9') return 1;
    return 0;
}

static int parse_int(const char *s, int *out) {
    int sign = 1; int v = 0; int seen = 0;
    if (!s || !*s) return 0;
    if (*s == '-') { sign = -1; s++; }
    else if (*s == '+') s++;
    while (*s >= '0' && *s <= '9') { v = v * 10 + (*s - '0'); s++; seen = 1; }
    if (!seen) return 0;
    *out = sign * v;
    return 1;
}

/* The last unrecognized -fopt-* spelling seen by config_apply_args(), so the
 * driver can refuse it instead of compiling with the flag silently dropped.
 * Empty means "none seen". */
static char g_fopt_unknown[96];

const char *config_unknown_fopt(void) {
    return g_fopt_unknown[0] ? g_fopt_unknown : 0;
}

void config_init(void) {
    g_config.enable_vla           = ARKCC_FEATURE_VLA;
    g_config.enable_complex       = ARKCC_FEATURE_COMPLEX;
    g_config.enable_wchar         = ARKCC_FEATURE_WCHAR;
    g_config.enable_trigraph      = ARKCC_FEATURE_TRIGRAPH;
    g_config.enable_fpu_hw        = ARKCC_FEATURE_FPU_HW;
    g_config.enable_dwarf         = ARKCC_FEATURE_DWARF;
    g_config.enable_opt_constfold = ARKCC_FEATURE_OPT_CONSTFOLD;
    g_config.enable_opt_dce       = ARKCC_FEATURE_OPT_DCE;
    /* 寄存器分配：代码按 profile 编进来（宿主 1 / 板端 0），但默认一律关——
     * 默认产物必须与旧版本逐字节相同，只有 -fopt-regalloc/--regalloc 才开。 */
    g_config.enable_opt_regalloc  = 0;
    g_config.enable_opt_regalloc_near = 0;
    g_config.enable_opt_vstack    = 0;
    g_config.enable_opt_addr      = 0;
    g_config.enable_opt_strength  = 0;
    g_config.enable_opt_cbz       = 0;
    g_config.enable_opt_branch    = 0;
    g_config.enable_opt_bitmask   = 0;
    g_config.enable_opt_imm       = 0;
    g_config.enable_opt_peep      = 0;
    g_config.enable_opt_cbranch   = 0;
    g_config.enable_opt_pair      = 0;
    g_config.enable_opt_prop      = 0;
    g_config.enable_opt_deadpush  = 0;
    g_config.enable_opt_cmat      = 0;
    g_config.enable_opt_slotreg   = 0;
    g_config.enable_opt_frame     = 0;
    g_config.enable_opt_voldmb    = 0;
    g_config.enable_opt_constcond = 0;
    g_config.enable_opt_boolmat = 0;
    g_config.enable_opt_volbar    = 0;
    g_config.enable_opt_vreg      = 0;
    g_config.enable_opt_constcache = 0;
    g_config.enable_opt_litpool   = 0;
    g_config.enable_opt_coalesce = 0;
    g_config.enable_opt_coal2    = 0;
    g_config.enable_opt_immreuse = 0;
    g_config.enable_opt_3addr    = 0;
    g_config.enable_opt_vregir   = 0;
    g_config.enable_opt_fullir   = 0;
    g_config.enable_opt_mem2reg  = 0;
    g_config.enable_opt_basekeep = 0;
    g_config.enable_opt_poolreload = 0;
    g_config.enable_opt_cmpbase = 0;
    g_config.enable_opt_poolshare = 0;
    g_config.enable_opt_litnarrow = 0;
    g_config.enable_opt_lowtmp = 0;
    g_config.enable_opt_boolbr = 0;
    g_config.enable_opt_reg16 = 0;
    g_config.enable_opt_reg16b = 0;
    g_config.enable_opt_cmphoist = 0;
    g_config.enable_opt_epimerge = 0;
    g_config.enable_opt_latefold = 0;
    g_config.enable_opt_widthfold = 0;
    g_config.enable_opt_bytefold = 0;
    g_config.enable_opt_slimfold = 0;
    g_config.enable_opt_deepfold = 0;
    g_config.enable_opt_dupfold = 0;
    g_config.enable_opt_thinfold = 0;
    g_config.enable_opt_microfold = 0;
    g_config.enable_opt_guardfold = 0;
    g_config.enable_opt_guardarm = 0;
    g_config.enable_opt_slimarm = 0;
    g_config.enable_opt_tailfold = 0;
    g_config.enable_opt_lastfold = 0;
    g_config.enable_opt_trimfold = 0;
    g_config.enable_opt_inline1 = 0;
    g_config.enable_opt_deadload = 0;
    g_config.enable_opt_reload = 0;
    g_config.enable_opt_tidy = 0;
    g_config.enable_opt_chainpred = 0;
    g_config.enable_opt_spill    = 0;
    g_config.enable_opt_ldhoist  = 0;
    g_config.enable_opt_stackframe = 0;
    g_config.enable_opt_deadins  = 0;
    g_config.enable_opt_ladderload  = 0;
    g_config.enable_opt_ladderstage = 0;
    g_config.enable_opt_birthdest   = 0;
    g_config.enable_opt_basefold    = 0;
    g_config.enable_opt_chainfold   = 0;
    g_config.enable_opt_pushpop     = 0;
    g_config.enable_opt_addrfold    = 0;
    g_config.enable_opt_remat       = 0;
    g_config.enable_opt_keep        = 0;
    g_config.enable_opt_deadblk     = 0;
    g_config.enable_opt_brclean     = 0;
    g_config.enable_opt_bittest     = 0;
    g_config.enable_opt_logbranch   = 0;
    g_config.enable_opt_vregemit    = 0;
    g_config.enable_opt_alloc       = 0;
    g_config.enable_opt_rstack      = 0;
    g_config.enable_opt_vemit       = 0;
    g_config.enable_opt_isel2       = 0;
    g_config.enable_opt_rmemit      = 0;
    g_config.enable_opt_ssaemit     = 0;
    g_config.enable_opt_bot2        = 0;
    g_config.enable_opt_boolfold    = 0;
    g_config.enable_opt_addrkeep    = 0;
    g_config.enable_opt_gvn         = 0;
    g_config.enable_opt_gbase       = 0;
    g_config.enable_opt_ubfx        = 0;
    g_config.enable_opt_arghint     = 0;
    g_config.enable_opt_widepool    = 0;
    g_config.enable_opt_split       = 0;
    g_config.enable_opt_copyprop  = 0;
    g_config.enable_opt_live      = 0;
    g_config.enable_opt_inline    = ARKCC_FEATURE_OPT_INLINE;
    g_config.enable_opt_vectorize = ARKCC_FEATURE_OPT_VECTORIZE;
    /* 0.8.0 的五个实验性开关：代码按 profile 编进来（见 arkcc_config.h），
     * 但默认一律关闭——默认行为与 0.7.0 逐字节相同，打开才会变。
     * 这样做是为了满足“开关关掉时零变化”，而不是因为新行为不值得默认开。 */
    g_config.enable_dce_cfg       = 0;
    g_config.enable_reloc_data    = 0;
    g_config.enable_reloc_text    = 0;
    g_config.enable_reg_top       = 0;
    g_config.enable_rt_lazy       = 0;
    g_config.enable_asm_extra     = 0;
    /* --warn-mem: 代码按 profile 编进来（宿主/交叉编译有，STM32_MIN 默认没有），
     * 运行期默认关——不开这个开关时，产物与 0.8.2 逐字节相同。 */
    g_config.enable_memlint       = 0;
    /* --warn-enum: 同样两层开关，运行期默认关；不开时产物与 0.8.3 逐字节相同。 */
    g_config.enable_enumcheck     = 0;
    g_config.enable_unused_result = 0;
    g_config.enable_warn_unreachable   = 0;
    g_config.enable_warn_unused_static = 0;
    g_config.enable_warn_recursion     = 0;
    /* --licm / --unroll: 同上——代码按 profile 编进来，运行期默认关，
     * 不打开时产物与 0.8.5 逐字节相同。 */
    g_config.enable_licm               = 0;
    g_config.enable_unroll             = 0;
    g_config.enable_tailmerge          = 0;
    g_config.enable_xblock             = 0;
    g_config.enable_tailcall           = 0;
    g_config.enable_divconst           = 0;
    g_config.enable_const_global       = 0;
#if ARKCC_FEATURE_SIZEWEIGHT
    /* --size-weight: 5 是四个历史常量所在的位置（12 / 8 / 3 / 4）。 */
    g_config.size_weight               = 5;
#endif
    /* --pipeline: 默认 FULL = 历史行为（每个 pass 自己的开关/级别决定），
     * 因此不写这个选项时产物与 0.8.4 逐字节相同。 */
    g_config.pipeline_profile     = ARK_PROFILE_FULL;
    g_config.opt_level            = 0;
    g_config.debug_info           = 0;
    g_config.split_sections       = 0;
    g_config.config_file          = 0;
    /* 0.6.x: armcc 5 compatible runtime switch defaults */
    g_config.enum_is_int          = 0;
    g_config.dollar_in_identifiers= 1;  /* armcc supports $ in identifiers by default */
    g_config.signed_chars         = 0;
    g_config.unsigned_chars       = 0;
    g_config.wchar16              = 0;
    g_config.wchar32              = 0;
    g_config.dwarf_version        = 0;
    g_config.scatter_file         = 0;
    g_config.fpu_type             = 0;
}

/* Apply "key=value" to g_config. section is the current INI section name ("features"/"general").
 * Unknown keys are silently ignored - the config file may contain items not yet recognized. */
static void apply_kv(const char *section, const char *key, const char *val) {
    if (!key || !val) return;
    if (ark_streq(section, "features")) {
        if (ark_streq(key, "vla"))            g_config.enable_vla           = parse_bool(val);
        else if (ark_streq(key, "complex"))   g_config.enable_complex       = parse_bool(val);
        else if (ark_streq(key, "wchar"))     g_config.enable_wchar         = parse_bool(val);
        else if (ark_streq(key, "trigraph"))  g_config.enable_trigraph      = parse_bool(val);
        else if (ark_streq(key, "fpu_hw"))    g_config.enable_fpu_hw        = parse_bool(val);
        else if (ark_streq(key, "dwarf"))     g_config.enable_dwarf         = parse_bool(val);
        else if (ark_streq(key, "opt_constfold")) g_config.enable_opt_constfold = parse_bool(val);
        else if (ark_streq(key, "opt_dce"))   g_config.enable_opt_dce       = parse_bool(val);
        else if (ark_streq(key, "opt_regalloc")) g_config.enable_opt_regalloc = parse_bool(val);
        else if (ark_streq(key, "opt_vreg"))      g_config.enable_opt_vreg      = parse_bool(val);
        else if (ark_streq(key, "opt_inline"))    g_config.enable_opt_inline    = parse_bool(val);
        else if (ark_streq(key, "opt_vectorize")) g_config.enable_opt_vectorize = parse_bool(val);
        else if (ark_streq(key, "dce_cfg"))       g_config.enable_dce_cfg = parse_bool(val);
        else if (ark_streq(key, "reloc_data"))    g_config.enable_reloc_data = parse_bool(val);
        else if (ark_streq(key, "reloc_text"))    g_config.enable_reloc_text = parse_bool(val);
        else if (ark_streq(key, "reg_top"))       g_config.enable_reg_top = parse_bool(val);
        else if (ark_streq(key, "rt_lazy"))       g_config.enable_rt_lazy = parse_bool(val);
        else if (ark_streq(key, "asm_extra"))     g_config.enable_asm_extra = parse_bool(val);
        else if (ark_streq(key, "warn_mem"))      g_config.enable_memlint = parse_bool(val);
        else if (ark_streq(key, "warn_enum"))     g_config.enable_enumcheck = parse_bool(val);
        else if (ark_streq(key, "warn_unused_result")) g_config.enable_unused_result = parse_bool(val);
        else if (ark_streq(key, "warn_unreachable"))   g_config.enable_warn_unreachable = parse_bool(val);
        else if (ark_streq(key, "warn_unused_static")) g_config.enable_warn_unused_static = parse_bool(val);
        else if (ark_streq(key, "warn_recursion"))     g_config.enable_warn_recursion = parse_bool(val);
        else if (ark_streq(key, "licm"))               g_config.enable_licm = parse_bool(val);
        else if (ark_streq(key, "unroll"))             g_config.enable_unroll = parse_bool(val);
        else if (ark_streq(key, "tailmerge") || ark_streq(key, "tail-merge"))
            g_config.enable_tailmerge = parse_bool(val);
        else if (ark_streq(key, "xblock") || ark_streq(key, "cross-block"))
            g_config.enable_xblock = parse_bool(val);
        else if (ark_streq(key, "tailcall") || ark_streq(key, "tail-call"))
            g_config.enable_tailcall = parse_bool(val);
        else if (ark_streq(key, "divconst") || ark_streq(key, "div-const"))
            g_config.enable_divconst = parse_bool(val);
        else if (ark_streq(key, "const_global") || ark_streq(key, "const-global"))
            g_config.enable_const_global = parse_bool(val);
        else if (ark_streq(key, "pipeline")) {
            /* An unknown spelling is reported rather than ignored: a config
             * file that says "pipeline = lti" and is silently treated as
             * "full" is the kind of answer this project refuses to give. */
            int prof = pipeline_profile_parse(val);
            if (prof < 0) {
                diag_tool(DIAG_SEV_WARNING, g_config.config_file,
                          "unknown pipeline \"%s\" (expected lite or full); "
                          "the value is ignored", val, 0,0,0,0,0);
            } else {
                g_config.pipeline_profile = prof;
            }
        }
    } else if (ark_streq(section, "general")) {
        if (ark_streq(key, "opt_level")) {
            int v = 0;
            if (parse_int(val, &v)) {
                if (v < 0) v = 0;
                if (v > 2) v = 2;
                g_config.opt_level = v;
            }
        } else if (ark_streq(key, "debug_info")) {
            g_config.debug_info = parse_bool(val) ? 1 : 0;
        } else if (ark_streq(key, "split_sections") || ark_streq(key, "function-sections")) {
            g_config.split_sections = parse_bool(val) ? 1 : 0;
#if ARKCC_FEATURE_SIZEWEIGHT
        } else if (ark_streq(key, "size_weight") || ark_streq(key, "size-weight")) {
            /* 越界不夹紧：把 42 静默当成 9 等于替用户改了他写的配置。 */
            int v = 0;
            if (!parse_int(val, &v) || v < 0 || v > 9) {
                diag_tool(DIAG_SEV_WARNING, g_config.config_file,
                          "size_weight \"%s\" is not 0..9; the value is ignored",
                          val, 0,0,0,0,0);
            } else {
                g_config.size_weight = v;
            }
#endif
        }
    }
}

void config_load_file(const char *path) {
    static char cfg_buf[4096];
    char section[64] = "";
    int len;
    int i;
    char *line_start;
    if (!path) return;
    /* Read the entire config file at once via fs_read_file (host=stdio, STM32=W25Q Flash).
     * Silently fall back to compile-time defaults on failure. */
    len = fs_read_file(path, cfg_buf, (int)sizeof(cfg_buf) - 1);
    if (len < 0) {
        diag_tool(DIAG_SEV_WARNING, path,
                  "cannot open config file, compile-time defaults are used",
                  0,0,0,0,0,0);
        return;
    }
    cfg_buf[len] = 0;
    g_config.config_file = path;
    /* Parse line by line: split by \n manually. Handle CR/LF too. */
    line_start = cfg_buf;
    for (i = 0; i <= len; i++) {
        if (i == len || cfg_buf[i] == '\n') {
            char *p = line_start;
            char *key;
            char *val;
            char *eq;
            char *end;
            /* Truncate current line */
            if (i < len) cfg_buf[i] = 0;
            /* Strip trailing \r */
            {
                int ll = (int)(&cfg_buf[i] - p);
                while (ll > 0 && (p[ll-1] == '\r')) { p[ll-1] = 0; ll--; }
            }
            /* Skip leading whitespace */
            while (*p == ' ' || *p == '\t') p++;
            /* Empty line / comment */
            if (*p == 0 || *p == ';' || *p == '#') {
                line_start = &cfg_buf[i + 1];
                continue;
            }
            /* Section name [section] */
            if (*p == '[') {
                char *q = p + 1;
                char *e = q;
                while (*e && *e != ']') e++;
                *e = 0;
                {
                    int k = 0;
                    while (q[k] && k < (int)sizeof(section) - 1) { section[k] = q[k]; k++; }
                    section[k] = 0;
                }
                line_start = &cfg_buf[i + 1];
                continue;
            }
            /* key=value */
            eq = p;
            while (*eq && *eq != '=') eq++;
            if (*eq != '=') {
                line_start = &cfg_buf[i + 1];
                continue;
            }
            *eq = 0;
            /* Strip trailing whitespace from key */
            end = eq;
            while (end > p && (end[-1] == ' ' || end[-1] == '\t')) { end--; *end = 0; }
            key = p;
            val = eq + 1;
            /* Skip leading whitespace in val */
            while (*val == ' ' || *val == '\t') val++;
            /* Strip trailing whitespace from val */
            {
                char *ve = val;
                while (*ve) ve++;
                while (ve > val && (ve[-1] == ' ' || ve[-1] == '\t')) { ve--; *ve = 0; }
            }
            apply_kv(section, key, val);
            line_start = &cfg_buf[i + 1];
        }
    }
}

/* Command line recognizes the following arguments and updates g_config:
 *   -O0/-O1/-O2/-O3  : opt_level
 *   -g               : debug_info=1
 *   -fno-<feature>   : disable a feature
 *   -f<feature>      : enable a feature
 *   -config <file>   : config file path (recorded only, not loaded here; main handles it)
 *
 * Feature names: vla/complex/wchar/trigraph/fpu/fpu_hw/dwarf/opt-constfold/
 *               opt-dce/opt-regalloc/constfold/dce/regalloc
 * Unrecognized arguments are left untouched (main still handles -o/-target/-I etc.).
 *
 * 0.6.x adds armcc 5 style --xxx options (most silently accepted):
 *   --enum_is_int / -fenum-is-int / --dollar / --signed_chars / --unsigned_chars
 *   --wchar16 / --wchar32 / --dwarf2 / --dwarf3 / --scatter <file> / --fpu <name>
 *   --thumb / --arm / --remarks / --autoinline / --no_autoinline
 *   --vectorize / --no_vectorize / --split_sections / --library_type
 *   --locale / --multibyte_chars / --data_reorder / --diag_style
 *   --remove_unneeded_entities
 *   --cpp : error "C++ not supported"
 */
/* S206: the 66 non-fold flags of the recommended chain (S16 base chain 33 +
 * S202 recommended chain B1-B3 33) tied to the -O level together with the
 * fold preset below.
 *   a (lvl >= 1): S16 base chain 33
 *   b (lvl >= 2): B1-B3 33
 * Every bit is ANDed with its compile-time feature macro so a cropped build
 * simply leaves that pass off instead of failing the -O level. */
static void config_apply_opt66(int a, int b) {
    g_config.enable_opt_coalesce = a && ARKCC_FEATURE_OPT_COALESCE;
    g_config.enable_opt_addr = a && ARKCC_FEATURE_OPT_ADDR;
    g_config.enable_opt_branch = a && ARKCC_FEATURE_OPT_BRANCH;
    g_config.enable_opt_cbranch = a && ARKCC_FEATURE_OPT_CBRANCH;
    g_config.enable_opt_cbz = a && ARKCC_FEATURE_OPT_CBZ;
    g_config.enable_opt_constcache = a && ARKCC_FEATURE_OPT_CONSTCACHE;
    g_config.enable_opt_copyprop = a && ARKCC_FEATURE_OPT_COPYPROP;
    g_config.enable_opt_deadpush = a && ARKCC_FEATURE_OPT_DEADPUSH;
    g_config.enable_opt_imm = a && ARKCC_FEATURE_OPT_IMM;
    g_config.enable_opt_live = a && ARKCC_FEATURE_OPT_LIVE;
    g_config.enable_opt_peep = a && ARKCC_FEATURE_OPT_PEEP;
    g_config.enable_opt_prop = a && ARKCC_FEATURE_OPT_PROP;
    g_config.enable_opt_slotreg = a && ARKCC_FEATURE_OPT_SLOTREG;
    g_config.enable_opt_strength = a && ARKCC_FEATURE_OPT_STRENGTH;
    g_config.enable_opt_vstack = a && ARKCC_FEATURE_OPT_VSTACK;
    g_config.enable_opt_vreg = a && ARKCC_FEATURE_OPT_VREG;
    g_config.enable_opt_cmat = a && ARKCC_FEATURE_OPT_CMAT;
    g_config.enable_opt_pair = a && ARKCC_FEATURE_OPT_PAIR;
    g_config.enable_opt_litpool = a && ARKCC_FEATURE_OPT_LITPOOL;
    g_config.enable_opt_frame = a && ARKCC_FEATURE_OPT_FRAME;
    g_config.enable_opt_voldmb = a && ARKCC_FEATURE_OPT_VOLDBM;
    g_config.enable_opt_constcond = a && ARKCC_FEATURE_OPT_CONSTCOND;
    g_config.enable_opt_boolmat = a && ARKCC_FEATURE_OPT_BOOLMAT;
    g_config.enable_opt_exit = a && ARKCC_FEATURE_OPT_EXIT;
    g_config.enable_opt_bitmask = a && ARKCC_FEATURE_OPT_BITMASK;
    g_config.enable_opt_spill = a && ARKCC_FEATURE_OPT_SPILL;
    g_config.enable_opt_ldhoist = a && ARKCC_FEATURE_OPT_LDHOIST;
    g_config.enable_opt_stackframe = a && ARKCC_FEATURE_OPT_STACKFRAME;
    g_config.enable_opt_deadins = a && ARKCC_FEATURE_OPT_DEADINS;
    g_config.enable_opt_ladderload = a && ARKCC_FEATURE_OPT_LADDER;
    g_config.enable_opt_ladderstage = a && ARKCC_FEATURE_OPT_LADDER;
    g_config.enable_opt_birthdest = a && ARKCC_FEATURE_OPT_REGBIRTH;
    g_config.enable_opt_basefold = a && ARKCC_FEATURE_OPT_REGBIRTH;
    g_config.enable_opt_bot2 = b && ARKCC_FEATURE_OPT_BOT2;
    g_config.enable_opt_chainfold = b && ARKCC_FEATURE_OPT_CHAINFOLD;
    g_config.enable_opt_pushpop = b && ARKCC_FEATURE_OPT_PUSHPOP;
    g_config.enable_opt_addrfold = b && ARKCC_FEATURE_OPT_ADDRFOLD;
    g_config.enable_opt_remat = b && ARKCC_FEATURE_OPT_REMAT;
    g_config.enable_opt_deadblk = b && ARKCC_FEATURE_OPT_DEADBLK;
    g_config.enable_opt_brclean = b && ARKCC_FEATURE_OPT_BRCLEAN;
    g_config.enable_opt_logbranch = b && ARKCC_FEATURE_OPT_LOGBRANCH;
    g_config.enable_opt_isel2 = b && ARKCC_FEATURE_OPT_ISEL2;
    g_config.enable_opt_boolfold = b && ARKCC_FEATURE_OPT_BOOLFOLD;
    g_config.enable_opt_split = b && ARKCC_FEATURE_OPT_SPLIT;
    g_config.enable_opt_arghint = b && ARKCC_FEATURE_OPT_ARGHINT;
    g_config.enable_opt_widepool = b && ARKCC_FEATURE_OPT_WIDEPOOL;
    g_config.enable_opt_vregir = b && ARKCC_FEATURE_OPT_VREGIR;
    g_config.enable_opt_3addr = b && ARKCC_FEATURE_OPT_3ADDR;
    g_config.enable_opt_keep = b && ARKCC_FEATURE_OPT_KEEP;
    g_config.enable_opt_coal2 = b && ARKCC_FEATURE_OPT_COAL2;
    g_config.enable_opt_immreuse = b && ARKCC_FEATURE_OPT_IMMREUSE;
    g_config.enable_opt_fullir = b && ARKCC_FEATURE_OPT_FULLIR;
    g_config.enable_opt_mem2reg = b && ARKCC_FEATURE_OPT_MEM2REG;
    g_config.enable_opt_poolreload = b && ARKCC_FEATURE_OPT_POOLRELOAD;
    g_config.enable_opt_cmpbase = b && ARKCC_FEATURE_OPT_CMPBASE;
    g_config.enable_opt_poolshare = b && ARKCC_FEATURE_OPT_POOLSHARE;
    g_config.enable_opt_litnarrow = b && ARKCC_FEATURE_OPT_LITNARROW;
    g_config.enable_opt_lowtmp = b && ARKCC_FEATURE_OPT_LOWTMP;
    g_config.enable_opt_boolbr = b && ARKCC_FEATURE_OPT_BOOLBR;
    g_config.enable_opt_reg16 = b && ARKCC_FEATURE_OPT_REG16;
    g_config.enable_opt_reg16b = b && ARKCC_FEATURE_OPT_REG16B;
    g_config.enable_opt_cmphoist = b && ARKCC_FEATURE_OPT_CMPHOIST;
    g_config.enable_opt_epimerge = b && ARKCC_FEATURE_OPT_EPIMERGE;
    g_config.enable_opt_latefold = b && ARKCC_FEATURE_OPT_LATEFOLD;
    g_config.enable_opt_widthfold = b && ARKCC_FEATURE_OPT_WIDTHFOLD;
    g_config.enable_opt_bytefold = b && ARKCC_FEATURE_OPT_BYTEFOLD;
    /* S218: -fopt-chainpred joins the recommended chain (78 flags) and the
     * -O2 / -O3 preset (81 bits); -O1 keeps b = 0 so it stays off there. */
    g_config.enable_opt_chainpred = b && ARKCC_FEATURE_OPT_CHAINPRED;
    /* S219: -fopt-tidy joins the recommended chain (79 flags) and the
     * -O2 / -O3 preset (82 bits); -O1 keeps b = 0 so it stays off there. */
    g_config.enable_opt_tidy = b && ARKCC_FEATURE_OPT_TIDY;
}

/* S203: fold preset tied to the -O level.
 *   -O0: none of the eleven S192-S202 fold passes
 *   -O1: slimfold, deepfold, dupfold, thinfold, microfold   (S192-S196)
 *   -O2: all eleven (adds guardfold, guardarm, slimarm, tailfold,
 *                    lastfold, trimfold)                     (S197-S202)
 * A pass that was cropped out of this build (ARKCC_FEATURE_OPT_x == 0)
 * simply stays off: the preset must never turn -O2 into a hard error on a
 * trimmed compiler.  Spelling one of the passes out on the command line
 * (any -fopt-* / -fno-opt-*) selects manual mode and the preset is not
 * expanded at all, so existing per-pass invocations keep their old image. */
static void config_apply_fold_preset(int lvl) {
    int p1 = (lvl >= 1);
    int p2 = (lvl >= 2);
    g_config.enable_opt_slimfold  = p1 && ARKCC_FEATURE_OPT_SLIMFOLD;
    g_config.enable_opt_deepfold  = p1 && ARKCC_FEATURE_OPT_DEEPFOLD;
    g_config.enable_opt_dupfold   = p1 && ARKCC_FEATURE_OPT_DUPFOLD;
    g_config.enable_opt_thinfold  = p1 && ARKCC_FEATURE_OPT_THINFOLD;
    g_config.enable_opt_microfold = p1 && ARKCC_FEATURE_OPT_MICROFOLD;
    g_config.enable_opt_guardfold = p2 && ARKCC_FEATURE_OPT_GUARDFOLD;
    g_config.enable_opt_guardarm  = p2 && ARKCC_FEATURE_OPT_GUARDARM;
    g_config.enable_opt_slimarm   = p2 && ARKCC_FEATURE_OPT_SLIMARM;
    g_config.enable_opt_tailfold  = p2 && ARKCC_FEATURE_OPT_TAILFOLD;
    g_config.enable_opt_lastfold  = p2 && ARKCC_FEATURE_OPT_LASTFOLD;
    g_config.enable_opt_trimfold  = p2 && ARKCC_FEATURE_OPT_TRIMFOLD;
    /* S213: the three S208 passes (docs/S213O2PRESET.md) join the -O2 / -O3
     * preset.  -O1 (p2 = 0) and -fopt-all (config_apply_opt_all) keep the
     * 77-flag chain on purpose. */
    g_config.enable_opt_inline1   = p2 && ARKCC_FEATURE_OPT_INLINE1;
    g_config.enable_opt_deadload  = p2 && ARKCC_FEATURE_OPT_DEADLOAD;
    g_config.enable_opt_reload    = p2 && ARKCC_FEATURE_OPT_RELOAD;
}

/* All eleven fold passes at once: the -O2 preset set, or none at all
 * (-fno-opt-fold).  A cropped build only gets the passes it compiled in. */
static void config_apply_fold_all(int enable) {
    g_config.enable_opt_slimfold  = enable && ARKCC_FEATURE_OPT_SLIMFOLD;
    g_config.enable_opt_deepfold  = enable && ARKCC_FEATURE_OPT_DEEPFOLD;
    g_config.enable_opt_dupfold   = enable && ARKCC_FEATURE_OPT_DUPFOLD;
    g_config.enable_opt_thinfold  = enable && ARKCC_FEATURE_OPT_THINFOLD;
    g_config.enable_opt_microfold = enable && ARKCC_FEATURE_OPT_MICROFOLD;
    g_config.enable_opt_guardfold = enable && ARKCC_FEATURE_OPT_GUARDFOLD;
    g_config.enable_opt_guardarm  = enable && ARKCC_FEATURE_OPT_GUARDARM;
    g_config.enable_opt_slimarm   = enable && ARKCC_FEATURE_OPT_SLIMARM;
    g_config.enable_opt_tailfold  = enable && ARKCC_FEATURE_OPT_TAILFOLD;
    g_config.enable_opt_lastfold  = enable && ARKCC_FEATURE_OPT_LASTFOLD;
    g_config.enable_opt_trimfold  = enable && ARKCC_FEATURE_OPT_TRIMFOLD;
}

/* S206: all 77 recommended-chain flags at once (-fopt-all / -fno-opt-all).
 * Master switch: not a manual-mode selector, filtered by the feature macros. */
static void config_apply_opt_all(int enable) {
    config_apply_opt66(enable, enable);
    config_apply_fold_all(enable);
    /* S213: the -O2 preset now carries inline1/deadload/reload too, so
     * -fno-opt-all clears them as well -- `-O2 -fno-opt-all` stays the
     * "preset all off" arm it always was.  -fopt-all does NOT set them:
     * it is still the 77-flag recommended chain (S213 section 3.7). */
    if (!enable) {
        g_config.enable_opt_inline1 = 0;
        g_config.enable_opt_deadload = 0;
        g_config.enable_opt_reload  = 0;
        g_config.enable_opt_chainpred = 0;
        g_config.enable_opt_tidy = 0;
    }
}

static int config_has_explicit_opt_flag(int argc, char **argv) {
    int i;
    for (i = 1; i < argc; i++) {
        const char *a = argv[i];
        if (!a) continue;
        /* The master switch -fopt-fold / -fno-opt-fold is part of the
         * preset itself, not a per-pass manual selection: it does not
         * turn the preset off, it requests or clears the fold set. */
        if (strcmp(a, "-fopt-fold") == 0 || strcmp(a, "-fno-opt-fold") == 0 ||
            strcmp(a, "-fopt-all") == 0 || strcmp(a, "-fno-opt-all") == 0)
            continue;
        if (strncmp(a, "-fopt-", 6) == 0 || strncmp(a, "-fno-opt-", 9) == 0)
            return 1;
    }
    return 0;
}

void config_apply_args(int argc, char **argv) {
    int i;
    int manual_opt = 0;
    if (!argv) return;
    manual_opt = config_has_explicit_opt_flag(argc, argv);
    for (i = 1; i < argc; i++) {
        const char *a = argv[i];
        if (!a || a[0] != '-') continue;
        if (a[0] == '-' && a[1] == 'O' && a[2] >= '0' && a[2] <= '9' && a[3] == 0) {
            g_config.opt_level = a[2] - '0';
            if (g_config.opt_level > 2) g_config.opt_level = 2;
            /* -O2 auto-enables inlining and vectorization */
            if (g_config.opt_level >= 2) {
                g_config.enable_opt_inline    = 1;
                g_config.enable_opt_vectorize = 1;
            }
            if (!manual_opt) {
                config_apply_opt66(g_config.opt_level >= 1,
                                   g_config.opt_level >= 2);
                config_apply_fold_preset(g_config.opt_level);
            }
            continue;
        }
        if (ark_streq(a, "-g")) {
            g_config.debug_info = 1;
            /* The ARM emitter gates .debug_info/.debug_abbrev/.debug_line on
             * dwarf_version >= 2, so plain -g used to set a flag that nothing
             * read and produced no debug sections at all. Map -g onto DWARF 2
             * (the oldest supported level); an explicit --dwarf2/--dwarf3 seen
             * later on the command line still wins. */
            if (g_config.dwarf_version < 2) g_config.dwarf_version = 2;
            continue;
        }
        if (ark_streq(a, "-config") && i + 1 < argc) {
            /* Record path only; loading is done by main before calling config_apply_args */
            g_config.config_file = argv[i + 1];
            i++;
            continue;
        }
        /* --cpp: arkcc does not support C++; report error explicitly */
        if (ark_streq(a, "--cpp")) {
            /* Counted as an error, so the driver's exit code is non-zero:
             * telling the user "not supported" and then exiting 0 is the same
             * silent-wrong-answer failure the diagnostic layer exists to stop. */
            diag_tool(DIAG_SEV_ERROR, "arkcc",
                      "C++ (--cpp) is not supported", 0,0,0,0,0,0);
            continue;
        }
        /* 0.6.x: armcc 5 style --xxx options */
        if (ark_streq(a, "--enum_is_int") || ark_streq(a, "-fenum-is-int")) {
            g_config.enum_is_int = 1;
            continue;
        }
        if (ark_streq(a, "--dollar")) {
            g_config.dollar_in_identifiers = 1;
            continue;
        }
        if (ark_streq(a, "--signed_chars")) {
            g_config.signed_chars = 1;
            g_config.unsigned_chars = 0;
            continue;
        }
        if (ark_streq(a, "--unsigned_chars")) {
            g_config.unsigned_chars = 1;
            g_config.signed_chars = 0;
            continue;
        }
        if (ark_streq(a, "--wchar16")) {
            g_config.wchar16 = 1;
            g_config.wchar32 = 0;
            continue;
        }
        if (ark_streq(a, "--wchar32")) {
            g_config.wchar32 = 1;
            g_config.wchar16 = 0;
            continue;
        }
        if (ark_streq(a, "--dwarf2")) { g_config.dwarf_version = 2; continue; }
        if (ark_streq(a, "--dwarf3")) { g_config.dwarf_version = 3; continue; }
        if (ark_streq(a, "--scatter") && i + 1 < argc) {
            g_config.scatter_file = argv[i + 1];
            i++;
            continue;
        }
        /* -T/--linker-script: GNU ld style. Stored separately so the backend
         * can parse it via linker_script_parse_file and the -S mode can do
         * .ld -> .sct conversion. */
        if ((ark_streq(a, "-T") || ark_streq(a, "--linker-script") ||
             ark_streq(a, "--script")) && i + 1 < argc) {
            g_config.linker_script = argv[i + 1];
            i++;
            continue;
        }
        if (ark_streq(a, "--fpu") && i + 1 < argc) {
            const char *name = argv[i + 1];
            g_config.fpu_type = name;
            /* Simplified: none -> disable FPU; others -> enable FPU */
            if (ark_streq(name, "none")) g_config.enable_fpu_hw = 0;
            else                          g_config.enable_fpu_hw = 1;
            i++;
            continue;
        }
        /* Silently accepted armcc 5 options (no effect on code generation) */
        if (ark_streq(a, "--thumb") || ark_streq(a, "--arm") ||
            ark_streq(a, "--remarks") ||
            ark_streq(a, "--library_type") || ark_streq(a, "--locale") ||
            ark_streq(a, "--multibyte_chars") || ark_streq(a, "--data_reorder") ||
            ark_streq(a, "--diag_style") ||
            ark_streq(a, "--remove_unneeded_entities")) {
            continue;
        }
        /* --autoinline / --no_autoinline: enable/disable auto inlining */
        if (ark_streq(a, "--autoinline")) {
            g_config.enable_opt_inline = 1;
            continue;
        }
        if (ark_streq(a, "--no_autoinline")) {
            g_config.enable_opt_inline = 0;
            continue;
        }
        /* --vectorize / --no_vectorize: enable/disable auto vectorization */
        if (ark_streq(a, "--vectorize")) {
            g_config.enable_opt_vectorize = 1;
            continue;
        }
        if (ark_streq(a, "--no_vectorize")) {
            g_config.enable_opt_vectorize = 0;
            continue;
        }
        /* -fno-xxx / -fxxx */
        if (a[0] == '-' && a[1] == 'f') {
            int enable;
            const char *name;
            if (a[2] == 'n' && a[3] == 'o' && a[4] == '-') {
                enable = 0;
                name = a + 5;
            } else {
                enable = 1;
                name = a + 2;
            }
            if (!*name) continue;
            if (ark_streq(name, "opt-fold")) {
                config_apply_fold_all(enable);
            }
            else if (ark_streq(name, "opt-all")) {
                config_apply_opt_all(enable);
            }
            else if (ark_streq(name, "vla"))            g_config.enable_vla           = enable;
            else if (ark_streq(name, "complex"))        g_config.enable_complex       = enable;
            else if (ark_streq(name, "wchar"))          g_config.enable_wchar         = enable;
            else if (ark_streq(name, "trigraph"))       g_config.enable_trigraph      = enable;
            else if (ark_streq(name, "fpu") || ark_streq(name, "fpu_hw") || ark_streq(name, "fpu-hw"))
                g_config.enable_fpu_hw                  = enable;
            else if (ark_streq(name, "dwarf"))          g_config.enable_dwarf         = enable;
            else if (ark_streq(name, "opt-constfold") || ark_streq(name, "constfold"))
                g_config.enable_opt_constfold           = enable;
            else if (ark_streq(name, "opt-dce") || ark_streq(name, "dce"))
                g_config.enable_opt_dce                 = enable;
            else if (ark_streq(name, "opt-regalloc") || ark_streq(name, "regalloc"))
                g_config.enable_opt_regalloc            = enable;
            else if (ark_streq(name, "opt-regalloc-near") || ark_streq(name, "regalloc-near")) {
                g_config.enable_opt_regalloc_near       = enable;
                /* The near tier only changes how the pass above selects slots;
                 * on its own it did nothing at all, so "-fopt-regalloc-near"
                 * was a silent no-op that still looked like it had taken
                 * effect.  Asking for it now implies the pass.  Only on the
                 * enabling side, so "-fopt-regalloc -fno-opt-regalloc-near"
                 * keeps the pass on in the default tier. */
                if (enable) g_config.enable_opt_regalloc = 1;
            }
            else if (ark_streq(name, "opt-vstack") || ark_streq(name, "vstack"))
                g_config.enable_opt_vstack              = enable;
            else if (ark_streq(name, "opt-addr") || ark_streq(name, "addr"))
                g_config.enable_opt_addr                = enable;
            else if (ark_streq(name, "opt-strength") || ark_streq(name, "strength"))
                g_config.enable_opt_strength            = enable;
            else if (ark_streq(name, "opt-cbz") || ark_streq(name, "cbz"))
                g_config.enable_opt_cbz                 = enable;
            else if (ark_streq(name, "opt-branch") || ark_streq(name, "branch"))
                g_config.enable_opt_branch              = enable;
            else if (ark_streq(name, "opt-bitmask") || ark_streq(name, "bitmask"))
                g_config.enable_opt_bitmask             = enable;
            else if (ark_streq(name, "opt-imm") || ark_streq(name, "imm"))
                g_config.enable_opt_imm                 = enable;
            else if (ark_streq(name, "opt-peep") || ark_streq(name, "peep"))
                g_config.enable_opt_peep                = enable;
            else if (ark_streq(name, "opt-cbranch") || ark_streq(name, "cbranch"))
                g_config.enable_opt_cbranch             = enable;
            else if (ark_streq(name, "opt-pair") || ark_streq(name, "pair"))
                g_config.enable_opt_pair                = enable;
            else if (ark_streq(name, "opt-prop") || ark_streq(name, "prop"))
                g_config.enable_opt_prop                = enable;
            else if (ark_streq(name, "opt-deadpush") || ark_streq(name, "deadpush"))
                g_config.enable_opt_deadpush            = enable;
            else if (ark_streq(name, "opt-cmat") || ark_streq(name, "cmat"))
                g_config.enable_opt_cmat                = enable;
            else if (ark_streq(name, "opt-slotreg") || ark_streq(name, "slotreg"))
                g_config.enable_opt_slotreg             = enable;
            else if (ark_streq(name, "opt-frame") || ark_streq(name, "frame"))
                g_config.enable_opt_frame               = enable;
            else if (ark_streq(name, "opt-voldmb") || ark_streq(name, "voldmb"))
                g_config.enable_opt_voldmb              = enable;
            else if (ark_streq(name, "opt-constcond") || ark_streq(name, "constcond"))
                g_config.enable_opt_constcond           = enable;
            else if (ark_streq(name, "opt-boolmat") || ark_streq(name, "boolmat"))
                g_config.enable_opt_boolmat             = enable;
            else if (ark_streq(name, "opt-exit") || ark_streq(name, "exit"))
                g_config.enable_opt_exit                = enable;
            else if (ark_streq(name, "opt-volbar") || ark_streq(name, "volbar"))
                g_config.enable_opt_volbar              = enable;
            else if (ark_streq(name, "opt-vreg") || ark_streq(name, "vreg"))
                g_config.enable_opt_vreg                = enable;
            else if (ark_streq(name, "opt-litpool") || ark_streq(name, "litpool"))
                g_config.enable_opt_litpool             = enable;
            else if (ark_streq(name, "opt-constcache") || ark_streq(name, "constcache"))
                g_config.enable_opt_constcache          = enable;
            else if (ark_streq(name, "opt-copyprop") || ark_streq(name, "copyprop"))
                g_config.enable_opt_copyprop            = enable;
            else if (ark_streq(name, "opt-live") || ark_streq(name, "live"))
                g_config.enable_opt_live                = enable;
            else if (ark_streq(name, "opt-coalesce") || ark_streq(name, "coalesce"))
                g_config.enable_opt_coalesce            = enable;
            else if (ark_streq(name, "opt-coal2") || ark_streq(name, "coal2"))
                g_config.enable_opt_coal2               = enable;
            else if (ark_streq(name, "opt-immreuse") || ark_streq(name, "immreuse"))
                g_config.enable_opt_immreuse            = enable;
            else if (ark_streq(name, "opt-3addr") || ark_streq(name, "3addr"))
                g_config.enable_opt_3addr               = enable;
            else if (ark_streq(name, "opt-vregir") || ark_streq(name, "vregir"))
                g_config.enable_opt_vregir              = enable;
            else if (ark_streq(name, "opt-fullir") || ark_streq(name, "fullir"))
                g_config.enable_opt_fullir              = enable;
            else if (ark_streq(name, "opt-mem2reg") || ark_streq(name, "mem2reg"))
                g_config.enable_opt_mem2reg             = enable;
            else if (ark_streq(name, "opt-basekeep") || ark_streq(name, "basekeep"))
                g_config.enable_opt_basekeep            = enable;
            else if (ark_streq(name, "opt-poolreload") || ark_streq(name, "poolreload"))
                g_config.enable_opt_poolreload          = enable;
            else if (ark_streq(name, "opt-cmpbase") || ark_streq(name, "cmpbase"))
                g_config.enable_opt_cmpbase             = enable;
            else if (ark_streq(name, "opt-poolshare") || ark_streq(name, "poolshare"))
                g_config.enable_opt_poolshare           = enable;
            else if (ark_streq(name, "opt-litnarrow") || ark_streq(name, "litnarrow"))
                g_config.enable_opt_litnarrow           = enable;
            else if (ark_streq(name, "opt-lowtmp") || ark_streq(name, "lowtmp"))
                g_config.enable_opt_lowtmp              = enable;
            else if (ark_streq(name, "opt-boolbr") || ark_streq(name, "boolbr"))
                g_config.enable_opt_boolbr              = enable;
            else if (ark_streq(name, "opt-reg16") || ark_streq(name, "reg16"))
                g_config.enable_opt_reg16               = enable;
            else if (ark_streq(name, "opt-reg16b") || ark_streq(name, "reg16b"))
                g_config.enable_opt_reg16b              = enable;
            else if (ark_streq(name, "opt-cmphoist") || ark_streq(name, "cmphoist"))
                g_config.enable_opt_cmphoist            = enable;
            else if (ark_streq(name, "opt-epimerge") || ark_streq(name, "epimerge"))
                g_config.enable_opt_epimerge            = enable;
            else if (ark_streq(name, "opt-latefold") || ark_streq(name, "latefold"))
                g_config.enable_opt_latefold            = enable;
            else if (ark_streq(name, "opt-widthfold") || ark_streq(name, "widthfold"))
                g_config.enable_opt_widthfold           = enable;
            else if (ark_streq(name, "opt-bytefold") || ark_streq(name, "bytefold"))
                g_config.enable_opt_bytefold            = enable;
            else if (ark_streq(name, "opt-slimfold") || ark_streq(name, "slimfold"))
                g_config.enable_opt_slimfold            = enable;
            else if (ark_streq(name, "opt-deepfold") || ark_streq(name, "deepfold"))
                g_config.enable_opt_deepfold            = enable;
            else if (ark_streq(name, "opt-dupfold") || ark_streq(name, "dupfold"))
                g_config.enable_opt_dupfold             = enable;
            else if (ark_streq(name, "opt-thinfold") || ark_streq(name, "thinfold"))
                g_config.enable_opt_thinfold            = enable;
            else if (ark_streq(name, "opt-microfold") || ark_streq(name, "microfold"))
                g_config.enable_opt_microfold           = enable;
            else if (ark_streq(name, "opt-guardfold") || ark_streq(name, "guardfold"))
                g_config.enable_opt_guardfold           = enable;
            else if (ark_streq(name, "opt-guardarm") || ark_streq(name, "guardarm"))
                g_config.enable_opt_guardarm            = enable;
            else if (ark_streq(name, "opt-slimarm") || ark_streq(name, "slimarm"))
                g_config.enable_opt_slimarm             = enable;
            else if (ark_streq(name, "opt-tailfold") || ark_streq(name, "tailfold"))
                g_config.enable_opt_tailfold            = enable;
            else if (ark_streq(name, "opt-lastfold") || ark_streq(name, "lastfold"))
                g_config.enable_opt_lastfold            = enable;
            else if (ark_streq(name, "opt-trimfold") || ark_streq(name, "trimfold"))
                g_config.enable_opt_trimfold            = enable;
            else if (ark_streq(name, "opt-inline1") || ark_streq(name, "inline1"))
                g_config.enable_opt_inline1             = enable;
            else if (ark_streq(name, "opt-deadload") || ark_streq(name, "deadload"))
                g_config.enable_opt_deadload            = enable;
            else if (ark_streq(name, "opt-reload") || ark_streq(name, "reload"))
                g_config.enable_opt_reload              = enable;
            else if (ark_streq(name, "opt-chainpred") || ark_streq(name, "chainpred"))
                g_config.enable_opt_chainpred           = enable;
            else if (ark_streq(name, "opt-tidy") || ark_streq(name, "tidy"))
                g_config.enable_opt_tidy                = enable;
            else if (ark_streq(name, "opt-spill") || ark_streq(name, "spill"))
                g_config.enable_opt_spill               = enable;
            else if (ark_streq(name, "opt-ldhoist") || ark_streq(name, "ldhoist"))
                g_config.enable_opt_ldhoist             = enable;
            else if (ark_streq(name, "opt-stackframe") || ark_streq(name, "stackframe"))
                g_config.enable_opt_stackframe          = enable;
            else if (ark_streq(name, "opt-deadins") || ark_streq(name, "deadins"))
                g_config.enable_opt_deadins             = enable;
            else if (ark_streq(name, "opt-ladderload") || ark_streq(name, "ladderload"))
                g_config.enable_opt_ladderload          = enable;
            else if (ark_streq(name, "opt-ladderstage") || ark_streq(name, "ladderstage"))
                g_config.enable_opt_ladderstage         = enable;
            else if (ark_streq(name, "opt-birthdest") || ark_streq(name, "birthdest"))
                g_config.enable_opt_birthdest           = enable;
            else if (ark_streq(name, "opt-basefold") || ark_streq(name, "basefold"))
                g_config.enable_opt_basefold            = enable;
            else if (ark_streq(name, "opt-chainfold") || ark_streq(name, "chainfold"))
                g_config.enable_opt_chainfold           = enable;
            else if (ark_streq(name, "opt-pushpop") || ark_streq(name, "pushpop"))
                g_config.enable_opt_pushpop             = enable;
            else if (ark_streq(name, "opt-addrfold") || ark_streq(name, "addrfold"))
                g_config.enable_opt_addrfold            = enable;
            else if (ark_streq(name, "opt-remat") || ark_streq(name, "remat"))
                g_config.enable_opt_remat               = enable;
            else if (ark_streq(name, "opt-keep") || ark_streq(name, "keep"))
                g_config.enable_opt_keep                = enable;
            else if (ark_streq(name, "opt-deadblk") || ark_streq(name, "deadblk"))
                g_config.enable_opt_deadblk             = enable;
            else if (ark_streq(name, "opt-brclean") || ark_streq(name, "brclean"))
                g_config.enable_opt_brclean             = enable;
            else if (ark_streq(name, "opt-bittest") || ark_streq(name, "bittest"))
                g_config.enable_opt_bittest             = enable;
            else if (ark_streq(name, "opt-logbranch") || ark_streq(name, "logbranch"))
                g_config.enable_opt_logbranch           = enable;
            else if (ark_streq(name, "opt-vregemit") || ark_streq(name, "vregemit"))
                g_config.enable_opt_vregemit            = enable;
            else if (ark_streq(name, "opt-alloc") || ark_streq(name, "alloc"))
                g_config.enable_opt_alloc               = enable;
            else if (ark_streq(name, "opt-rstack") || ark_streq(name, "rstack"))
                g_config.enable_opt_rstack              = enable;
            else if (ark_streq(name, "opt-vemit") || ark_streq(name, "vemit"))
                g_config.enable_opt_vemit               = enable;
            else if (ark_streq(name, "opt-isel2") || ark_streq(name, "isel2"))
                g_config.enable_opt_isel2               = enable;
            else if (ark_streq(name, "opt-rmemit") || ark_streq(name, "rmemit"))
                g_config.enable_opt_rmemit              = enable;
            else if (ark_streq(name, "opt-ssaemit") || ark_streq(name, "ssaemit"))
                g_config.enable_opt_ssaemit             = enable;
            else if (ark_streq(name, "opt-bot2") || ark_streq(name, "bot2"))
                g_config.enable_opt_bot2                = enable;
            else if (ark_streq(name, "opt-boolfold") || ark_streq(name, "boolfold"))
                g_config.enable_opt_boolfold            = enable;
            else if (ark_streq(name, "opt-addrkeep") || ark_streq(name, "addrkeep"))
                g_config.enable_opt_addrkeep            = enable;
            else if (ark_streq(name, "opt-gvn") || ark_streq(name, "gvn"))
                g_config.enable_opt_gvn                 = enable;
            else if (ark_streq(name, "opt-gbase") || ark_streq(name, "gbase"))
                g_config.enable_opt_gbase               = enable;
            else if (ark_streq(name, "opt-ubfx") || ark_streq(name, "ubfx"))
                g_config.enable_opt_ubfx                = enable;
            else if (ark_streq(name, "opt-arghint") || ark_streq(name, "arghint"))
                g_config.enable_opt_arghint             = enable;
            else if (ark_streq(name, "opt-widepool") || ark_streq(name, "widepool"))
                g_config.enable_opt_widepool            = enable;
            else if (ark_streq(name, "opt-split") || ark_streq(name, "split"))
                g_config.enable_opt_split               = enable;
            else if (ark_streq(name, "opt-inline") || ark_streq(name, "autoinline"))
                g_config.enable_opt_inline              = enable;
            else if (ark_streq(name, "opt-vectorize") || ark_streq(name, "vectorize"))
                g_config.enable_opt_vectorize           = enable;
            else if (ark_streq(name, "function-sections") || ark_streq(name, "split_sections"))
                g_config.split_sections                 = enable;
            else if (ark_streq(name, "enum-is-int"))   g_config.enum_is_int          = enable;
            else if (ark_streq(name, "dollar"))        g_config.dollar_in_identifiers= enable;
            /* -fopt-* is this compiler's own family (gcc has no such spelling),
             * so a name in it that matches nothing is a misspelling, not a
             * foreign flag.  Remember it and let the driver refuse it by name --
             * "flag silently dropped" is the one answer this compiler does not
             * give.  A bare -fxxx stays ignored below, so gcc-style flags keep
             * passing through as they always have. */
            else if (strncmp(name, "opt-", 4) == 0) {
                int q = 0;
                while (a[q] && q < (int)sizeof(g_fopt_unknown) - 1) {
                    g_fopt_unknown[q] = a[q];
                    q++;
                }
                g_fopt_unknown[q] = 0;
            }
        }
    }
}

void config_print(void) {
    ark_log("[arkcc] config:\n");
    ark_log("  vla=%d complex=%d wchar=%d trigraph=%d\n",
            g_config.enable_vla, g_config.enable_complex,
            g_config.enable_wchar, g_config.enable_trigraph);
    ark_log("  fpu_hw=%d dwarf=%d\n",
            g_config.enable_fpu_hw, g_config.enable_dwarf);
    ark_log("  opt_constfold=%d opt_dce=%d opt_regalloc=%d opt_regalloc_near=%d\n",
            g_config.enable_opt_constfold, g_config.enable_opt_dce,
            g_config.enable_opt_regalloc, g_config.enable_opt_regalloc_near);
    ark_log("  opt_inline=%d opt_vectorize=%d opt_vstack=%d opt_addr=%d opt_strength=%d\n",
            g_config.enable_opt_inline, g_config.enable_opt_vectorize,
            g_config.enable_opt_vstack, g_config.enable_opt_addr,
            g_config.enable_opt_strength);
    ark_log("  opt_cbz=%d opt_branch=%d\n",
            g_config.enable_opt_cbz, g_config.enable_opt_branch);
    ark_log("  opt_bitmask=%d\n", g_config.enable_opt_bitmask);
    ark_log("  opt_imm=%d opt_peep=%d opt_cbranch=%d opt_copyprop=%d opt_live=%d opt_pair=%d\n",
            g_config.enable_opt_imm, g_config.enable_opt_peep,
            g_config.enable_opt_cbranch, g_config.enable_opt_copyprop,
            g_config.enable_opt_live, g_config.enable_opt_pair);
    ark_log("  opt_prop=%d opt_deadpush=%d opt_cmat=%d opt_slotreg=%d\n",
            g_config.enable_opt_prop, g_config.enable_opt_deadpush,
            g_config.enable_opt_cmat, g_config.enable_opt_slotreg);
    ark_log("  opt_vreg=%d\n", g_config.enable_opt_vreg);
    ark_log("  opt_spill=%d\n", g_config.enable_opt_spill);
    ark_log("  opt_ldhoist=%d\n", g_config.enable_opt_ldhoist);
    ark_log("  opt_stackframe=%d opt_deadins=%d\n",
            g_config.enable_opt_stackframe, g_config.enable_opt_deadins);
    ark_log("  opt_ladderload=%d opt_ladderstage=%d\n",
            g_config.enable_opt_ladderload, g_config.enable_opt_ladderstage);
    ark_log("  opt_birthdest=%d opt_basefold=%d\n",
            g_config.enable_opt_birthdest, g_config.enable_opt_basefold);
    ark_log("  opt_chainfold=%d\n", g_config.enable_opt_chainfold);
    ark_log("  opt_pushpop=%d\n", g_config.enable_opt_pushpop);
    ark_log("  opt_addrfold=%d\n", g_config.enable_opt_addrfold);
    ark_log("  opt_remat=%d\n", g_config.enable_opt_remat);
    ark_log("  opt_keep=%d\n", g_config.enable_opt_keep);
    ark_log("  opt_deadblk=%d\n", g_config.enable_opt_deadblk);
    ark_log("  opt_brclean=%d\n", g_config.enable_opt_brclean);
    ark_log("  opt_bittest=%d\n", g_config.enable_opt_bittest);
    ark_log("  opt_logbranch=%d\n", g_config.enable_opt_logbranch);
    ark_log("  opt_vregemit=%d\n", g_config.enable_opt_vregemit);
    ark_log("  opt_alloc=%d\n", g_config.enable_opt_alloc);
    ark_log("  opt_rstack=%d\n", g_config.enable_opt_rstack);
    ark_log("  opt_vemit=%d\n", g_config.enable_opt_vemit);
    ark_log("  opt_isel2=%d\n", g_config.enable_opt_isel2);
    ark_log("  opt_rmemit=%d\n", g_config.enable_opt_rmemit);
    ark_log("  opt_ssaemit=%d\n", g_config.enable_opt_ssaemit);
    ark_log("  opt_bot2=%d opt_boolfold=%d opt_addrkeep=%d opt_gvn=%d"
            " opt_gbase=%d opt_ubfx=%d opt_arghint=%d opt_widepool=%d\n",
            g_config.enable_opt_bot2, g_config.enable_opt_boolfold,
            g_config.enable_opt_addrkeep, g_config.enable_opt_gvn,
            g_config.enable_opt_gbase, g_config.enable_opt_ubfx,
            g_config.enable_opt_arghint, g_config.enable_opt_widepool);
    ark_log("  opt_split=%d\n", g_config.enable_opt_split);
    ark_log("  opt_constcond=%d\n", g_config.enable_opt_constcond);
    ark_log("  opt_exit=%d\n", g_config.enable_opt_exit);
    ark_log("  opt_boolmat=%d\n", g_config.enable_opt_boolmat);
    ark_log("  opt_frame=%d opt_voldmb=%d opt_volbar=%d\n", g_config.enable_opt_frame,
            g_config.enable_opt_voldmb, g_config.enable_opt_volbar);
    ark_log("  opt_constcache=%d opt_litpool=%d\n", g_config.enable_opt_constcache,
            g_config.enable_opt_litpool);
    ark_log("  opt_coalesce=%d\n", g_config.enable_opt_coalesce);
    ark_log("  opt_coal2=%d\n", g_config.enable_opt_coal2);
    ark_log("  opt_immreuse=%d\n", g_config.enable_opt_immreuse);
    ark_log("  opt_3addr=%d\n", g_config.enable_opt_3addr);
    ark_log("  opt_vregir=%d\n", g_config.enable_opt_vregir);
    ark_log("  opt_fullir=%d\n", g_config.enable_opt_fullir);
    ark_log("  opt_mem2reg=%d\n", g_config.enable_opt_mem2reg);
    ark_log("  opt_basekeep=%d\n", g_config.enable_opt_basekeep);
    ark_log("  opt_poolreload=%d\n", g_config.enable_opt_poolreload);
    ark_log("  opt_cmpbase=%d\n", g_config.enable_opt_cmpbase);
    ark_log("  opt_poolshare=%d\n", g_config.enable_opt_poolshare);
    ark_log("  opt_litnarrow=%d\n", g_config.enable_opt_litnarrow);
    ark_log("  opt_lowtmp=%d\n", g_config.enable_opt_lowtmp);
    ark_log("  opt_boolbr=%d\n", g_config.enable_opt_boolbr);
    ark_log("  opt_reg16=%d\n", g_config.enable_opt_reg16);
    ark_log("  opt_reg16b=%d\n", g_config.enable_opt_reg16b);
    ark_log("  opt_cmphoist=%d\n", g_config.enable_opt_cmphoist);
    ark_log("  opt_epimerge=%d\n", g_config.enable_opt_epimerge);
    ark_log("  opt_latefold=%d\n", g_config.enable_opt_latefold);
    ark_log("  opt_widthfold=%d\n", g_config.enable_opt_widthfold);
    ark_log("  opt_bytefold=%d\n", g_config.enable_opt_bytefold);
    ark_log("  opt_slimfold=%d\n", g_config.enable_opt_slimfold);
    ark_log("  opt_deepfold=%d\n", g_config.enable_opt_deepfold);
    ark_log("  opt_dupfold=%d\n", g_config.enable_opt_dupfold);
    ark_log("  opt_thinfold=%d\n", g_config.enable_opt_thinfold);
    ark_log("  opt_microfold=%d\n", g_config.enable_opt_microfold);
    ark_log("  opt_guardfold=%d\n", g_config.enable_opt_guardfold);
    ark_log("  opt_guardarm=%d\n", g_config.enable_opt_guardarm);
    ark_log("  opt_slimarm=%d\n", g_config.enable_opt_slimarm);
    ark_log("  opt_tailfold=%d\n", g_config.enable_opt_tailfold);
    ark_log("  opt_lastfold=%d\n", g_config.enable_opt_lastfold);
    ark_log("  opt_trimfold=%d\n", g_config.enable_opt_trimfold);
    ark_log("  opt_inline1=%d\n", g_config.enable_opt_inline1);
    ark_log("  opt_deadload=%d\n", g_config.enable_opt_deadload);
    ark_log("  opt_reload=%d\n", g_config.enable_opt_reload);
    ark_log("  opt_chainpred=%d\n", g_config.enable_opt_chainpred);
    ark_log("  opt_tidy=%d\n", g_config.enable_opt_tidy);
    ark_log("  dce_cfg=%d reloc_data=%d reg_top=%d rt_lazy=%d asm_extra=%d\n",
            g_config.enable_dce_cfg, g_config.enable_reloc_data,
            g_config.enable_reg_top, g_config.enable_rt_lazy,
            g_config.enable_asm_extra);
    ark_log("  reloc_text=%d\n", g_config.enable_reloc_text);
    ark_log("  warn_mem=%d\n", g_config.enable_memlint);
    ark_log("  warn_enum=%d\n", g_config.enable_enumcheck);
    ark_log("  warn_unused_result=%d\n", g_config.enable_unused_result);
    ark_log("  warn_unreachable=%d\n", g_config.enable_warn_unreachable);
    ark_log("  warn_unused_static=%d\n", g_config.enable_warn_unused_static);
    ark_log("  warn_recursion=%d\n", g_config.enable_warn_recursion);
    ark_log("  licm=%d unroll=%d tailmerge=%d xblock=%d tailcall=%d divconst=%d\n",
            g_config.enable_licm, g_config.enable_unroll, g_config.enable_tailmerge,
            g_config.enable_xblock, g_config.enable_tailcall,
            g_config.enable_divconst);
    ark_log("  const_global=%d\n", g_config.enable_const_global);
#if ARKCC_FEATURE_SIZEWEIGHT
    ark_log("  size_weight=%d inline<=%d unroll<=%d tailmerge>=%d xblock>=%d\n",
            g_config.size_weight, ark_inline_threshold(), ark_unroll_max(),
            ark_tailmerge_min_len(), ark_xblock_min_len());
#endif
    ark_log("  pipeline=%s\n", pipeline_profile_name(g_config.pipeline_profile));
    ark_log("  opt_level=%d debug_info=%d split_sections=%d\n",
            g_config.opt_level, g_config.debug_info, g_config.split_sections);
    ark_log("  config_file=%s\n",
            g_config.config_file ? g_config.config_file : "(none)");
}
#if ARKCC_FEATURE_SIZEWEIGHT
/* 0.9.1 --size-weight: 0 = 速度优先（最多内联/展开），9 = 体积优先，5 = 历史
 * 常量。每张表的下标 5 必须与 0.9.0 的常量逐一相等（12 / 8 / 3 / 4）——这是
 * 「不写 --size-weight 产物逐字节不变」的全部依据，tests/run_sizeweight_tests.py
 * 会把这条对账直接打出来。 */
static const unsigned char ark_inline_thr[10]     = { 28, 24, 20, 17, 14, 12, 10, 8, 6, 4 };
static const unsigned char ark_unroll_max_tbl[10] = { 16, 14, 12, 10,  9,  8,  7, 6, 5, 4 };
static const unsigned char ark_tailmerge_len[10]  = {  6,  6,  5,  5,  4,  3,  3, 2, 2, 2 };
static const unsigned char ark_xblock_len[10]     = {  7,  7,  6,  6,  5,  4,  4, 3, 3, 3 };

static int ark_weight_index(void) {
    int w = g_config.size_weight;
    if (w < 0) w = 0;
    if (w > 9) w = 9;
    return w;
}

int ark_inline_threshold(void)  { return ark_inline_thr[ark_weight_index()]; }
int ark_unroll_max(void)        { return ark_unroll_max_tbl[ark_weight_index()]; }
int ark_tailmerge_min_len(void) { return ark_tailmerge_len[ark_weight_index()]; }
int ark_xblock_min_len(void)    { return ark_xblock_len[ark_weight_index()]; }
#endif

#ifndef VANTA_EMBED_H
#define VANTA_EMBED_H
/* Vanta embedding ABI v1. C11 and C++17. No arbitrary host capabilities.
 *
 * Caller must pass valid accessible buffers and live handles, and synchronize
 * destruction with invocations. All pointers returned by vanta_result_* are
 * read-only borrowed views whose lifetime is the result handle. Never free them
 * with a host allocator. Destroy handles with their own destroy routines.
 * A failed operation sets the out handle to NULL, never exposing partial output.
 * The VM is not an OS sandbox: use process isolation for untrusted guests.
 */
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#if defined(_WIN32)
# if defined(VANTA_EMBED_EXPORT)
#  define VANTA_API __declspec(dllexport)
# else
#  define VANTA_API __declspec(dllimport)
# endif
#else
# define VANTA_API __attribute__((visibility("default")))
#endif

#define VANTA_EMBED_ABI_VERSION 1u

typedef struct vanta_program vanta_program;
typedef struct vanta_result vanta_result;
typedef uint32_t vanta_status;
enum {
    VANTA_OK = 0,
    VANTA_BAD_ARGUMENT = 1,
    VANTA_VERIFY_ERROR = 2,
    VANTA_RUNTIME_ERROR = 3,
    VANTA_UNSUPPORTED_TYPE = 4,
    VANTA_OUT_OF_MEMORY = 5,
    VANTA_INTERNAL_ERROR = 6,
    VANTA_CANCELLED = 7
};

enum {
    VANTA_UNIT = 0,
    VANTA_INT = 1,
    VANTA_FLOAT = 2,
    VANTA_BOOL = 3,
    VANTA_STRING = 4
};
/* Fixed scalar ABI. Zero initialize, set type and the matching field only.
 * Bool uses integer=0 or 1. Strings use UTF-8 byte pointer + explicit length;
 * embedded NUL is allowed. All other values require a NULL text pointer and
 * zero text_len. The runtime copies input bytes before use.
 * UntrustedString, Bytes, List and opaque native types cannot cross this ABI.
 */
typedef struct vanta_value {
    uint32_t type;
    uint32_t reserved;
    int64_t integer;
    double number;
    const uint8_t *text;
    size_t text_len;
} vanta_value;

/* All fields positive. Initialize using vanta_limits_default.
 * Caps: 100M steps, 256 MiB allocation accounting, 128 frames,
 * 4096 total stack items, 100k list items, 1M string/output bytes.
 * Logical VM budgets, not a guarantee of process RSS or wall-clock time.
 */
typedef struct vanta_limits {
    uint32_t struct_size;
    uint32_t abi_version;
    uint64_t steps;
    uint64_t allocation_bytes;
    uint64_t output_bytes;
    uint64_t frame_depth;
    uint64_t stack_items;
    uint64_t list_items;
    uint64_t string_bytes;
} vanta_limits;

VANTA_API uint32_t vanta_abi_version(void);
/* Static diagnostic, no guest-controlled text. */
VANTA_API const char *vanta_status_message(vanta_status status);
VANTA_API vanta_status vanta_limits_default(vanta_limits *limits);
/* Read + independently verify complete VBC artifact, <= 4 MiB. */
VANTA_API vanta_status vanta_program_load(const uint8_t *data, size_t data_len,
                                          vanta_program **out);
VANTA_API void vanta_program_destroy(vanta_program *program);
/* Invoke any named guest-defined scalar function (including main).
 * Function name is ASCII identifier length 1..128. Native calls cannot be
 * invoked as entrypoints; the compiler-reserved __v8_ namespace is denied.
 * The host explicitly selects the allowed entrypoint;
 * scalar String input is trusted data, not automatically tainted.
 * Limits may be NULL to use defaults. Max 128 parameters.
 * Returns typed result and captured stdout only upon complete success.
 */
VANTA_API vanta_status vanta_program_invoke(const vanta_program *program,
    const char *name, size_t name_len, const vanta_value *args, size_t argc,
    const vanta_limits *limits, vanta_result **out);
/* Additive ABI-v1 entrypoint. Timeout 1..30000 ms; cooperative only.
 * It starts at VM execution, not source compilation, artifact load or host
 * marshalling. Native operations can overrun until the next checkpoint.
 * On timeout no result/output handle is returned. Use process containment
 * for a hard wall-clock bound. */
/* Host threads: the VM recurses natively up to frame_depth calls. Before each
 * guest call it checks the remaining native stack and fails with
 * VANTA_RUNTIME_ERROR ("native stack limit exceeded") instead of overflowing,
 * keeping 64 KiB free (256 KiB under AddressSanitizer). On a small stack,
 * such as musl's 128 KiB default, deep programs therefore fail cleanly; use
 * at least 1 MiB for full frame_depth. Where the stack bounds are unknown
 * (platforms other than Linux and macOS) only frame_depth applies.
 * fork: a child forked after an invocation can keep invoking; the native
 * worker pool runs serially in the child instead of waiting for the
 * parent's threads. Prefer fork+exec or spawn for new workers. */
VANTA_API vanta_status vanta_program_invoke_timed(const vanta_program *program,
    const char *name, size_t name_len, const vanta_value *args, size_t argc,
    const vanta_limits *limits, uint64_t timeout_ms, vanta_result **out);
VANTA_API vanta_status vanta_result_value(const vanta_result *result,
                                          vanta_value *out);
VANTA_API vanta_status vanta_result_output(const vanta_result *result,
                                          const uint8_t **data, size_t *len);
VANTA_API void vanta_result_destroy(vanta_result *result);

#ifdef __cplusplus
}
#endif
#endif

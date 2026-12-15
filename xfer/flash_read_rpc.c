/*
 * Read-only flash access over miio for yeelink.light.ceiling3 2.0.2_0048 and
 * yeelink.light.ceiling4 2.0.2_0056 ("transition stage 1").
 *
 * Replaces the handler of the debug method "miIO.iperf_client" in the stock method table
 * (Ceiling 3 entry 0x1014d79c, Ceiling 4 0x10151500; see lamps.py). Request:
 *     {"id":N,"method":"miIO.iperf_client","params":[offset,length]}
 * Reply:
 *     {"id":N,"result":[offset,"<base64 of length bytes>"]}
 * Data comes from the memory-mapped XIP window (flash offset + 0x10000000). Nothing is written.
 * Handler ABI and JSON calls mirror the stock miIO.get_ota_state handler (Ceiling 3: 0x100f8848).
 * The stock functions it calls are resolved per lamp in xfer/xfer_<lamp>.ld.
 * No .data/.bss: everything lives on the stack or in one heap block.
 */
#include <stdint.h>
#include <stddef.h>

#define XIP_BASE   0x10000000u
#define FLASH_SIZE 0x00400000u
#define MAX_LEN    512u

typedef struct { char *buf; uint32_t size; uint32_t pos; } jsmi_ctx_t;
typedef struct { uint32_t id; uint8_t flag; uint8_t pad[3]; uint32_t rsv; uint32_t len; char *buf; } miio_ack_t;
typedef struct { uint32_t id; uint8_t flag; uint8_t pad[3]; uint32_t channel_flags; uint32_t pload_len; const char *pload; } miio_req_t;
typedef int (*miio_ack_fn)(miio_ack_t *ack, void *req);

int  jsmi_compose_start(jsmi_ctx_t *c);
int  jsmi_set_object_begin(jsmi_ctx_t *c);
int  jsmi_set_object_end(jsmi_ctx_t *c);
int  jsmi_set_key_value_uint(jsmi_ctx_t *c, const char *key, uint32_t v);
int  jsmi_set_key_array_begin(jsmi_ctx_t *c, const char *key);
int  jsmi_set_key_array_end(jsmi_ctx_t *c);
int  FUN_100a9af0(jsmi_ctx_t *c, const char *raw_value, uint32_t len); /* append raw array value */
int  jsmi_compose_finish(jsmi_ctx_t *c, char **buf, uint32_t *len);
void *pvPortMalloc(size_t n);
void vPortFree(void *p);

static const char *find(const char *p, const char *end, const char *needle)
{
    for (; p < end; p++) {
        const char *a = p, *b = needle;
        while (*b && a < end && *a == *b) { a++; b++; }
        if (!*b) return a;
    }
    return NULL;
}

static const char *read_uint(const char *p, const char *end, uint32_t *out)
{
    uint32_t v = 0; int n = 0;
    while (p < end && (*p == ' ' || *p == ',' || *p == '[')) p++;
    while (p < end && *p >= '0' && *p <= '9' && n < 10) { v = v * 10u + (uint32_t)(*p - '0'); p++; n++; }
    if (n == 0) return NULL;
    *out = v;
    return p;
}

static uint32_t b64(const uint8_t *src, uint32_t len, char *dst)
{
    static const char t[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    uint32_t o = 0;
    for (uint32_t i = 0; i < len; i += 3) {
        uint32_t v = (uint32_t)src[i] << 16;
        if (i + 1 < len) v |= (uint32_t)src[i + 1] << 8;
        if (i + 2 < len) v |= src[i + 2];
        dst[o++] = t[(v >> 18) & 63];
        dst[o++] = t[(v >> 12) & 63];
        dst[o++] = (i + 1 < len) ? t[(v >> 6) & 63] : '=';
        dst[o++] = (i + 2 < len) ? t[v & 63] : '=';
    }
    return o;
}

static uint32_t utoa10(uint32_t v, char *dst)
{
    char tmp[10]; uint32_t n = 0, o = 0;
    do { tmp[n++] = (char)('0' + v % 10u); v /= 10u; } while (v);
    while (n) dst[o++] = tmp[--n];
    dst[o] = 0;
    return o;
}

__attribute__((used, section(".text.flash_read_rpc")))
int flash_read_rpc(miio_req_t *req, miio_ack_fn ack_fn, void *arg)
{
    if (req->flag != 0u || req->pload == NULL) return -1;
    const char *p = req->pload, *end = req->pload + req->pload_len;
    uint32_t off = 0, len = 0;
    p = find(p, end, "\"params\"");
    if (p) p = read_uint(p + 1, end, &off);   /* skip ':' */
    if (p) p = read_uint(p, end, &len);
    if (!p || len == 0u || len > MAX_LEN || off >= FLASH_SIZE || len > FLASH_SIZE - off) return -1;

    /* [compose 1024][quoted base64 <= 2 + 684 + 1][offset text 11] */
    char *mem = pvPortMalloc(1024u + 704u);
    if (!mem) return -1;
    char *q = mem + 1024, *num = mem + 1024 + 690;
    q[0] = '"';
    uint32_t n = b64((const uint8_t *)(XIP_BASE + off), len, q + 1);
    q[n + 1] = '"';
    q[n + 2] = 0;
    utoa10(off, num);

    jsmi_ctx_t c = { mem, 1024u, 0u };
    miio_ack_t ack = { 0 };
    ack.id = req->id;
    ack.flag = req->flag;
    int rc = -1;
    jsmi_compose_start(&c);
    jsmi_set_object_begin(&c);
    jsmi_set_key_value_uint(&c, "id", req->id);
    jsmi_set_key_array_begin(&c, "result");
    FUN_100a9af0(&c, num, 0u);
    FUN_100a9af0(&c, q, 0u);
    jsmi_set_key_array_end(&c);
    jsmi_set_object_end(&c);
    if (jsmi_compose_finish(&c, &ack.buf, &ack.len) == 0) rc = ack_fn(&ack, arg);
    vPortFree(mem);
    return rc;
}

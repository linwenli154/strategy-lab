"""One private CPU completion, xllamacpp 2026.12.13007 / llama.cpp 8f50b1db9 only.

The embedded HTTP server is deliberately never constructed. The parent supplies
the already SHA-256 verified official Qwen2.5 0.5B Q4_K_M weights directly.
"""

import ctypes as c
import hashlib
import json
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True


def request():
    if len(sys.argv) != 2:
        raise ValueError()
    path = Path(sys.argv[1])
    if not path.is_file() or path.stat().st_size != 491400032:
        raise ValueError()
    data = sys.stdin.buffer.read(16385)
    if len(data) > 16384:
        raise ValueError()
    obj = json.loads(data.decode("utf-8"))
    if type(obj) is not dict or set(obj) != {"system", "prompt"}:
        raise ValueError()
    for value in obj.values():
        if not isinstance(value, str) or not value.strip() or "<|" in value or "\0" in value:
            raise ValueError()
    return os.fsencode(path), obj["system"], obj["prompt"]


def run():
    path, system, prompt = request()
    import xllamacpp

    # Linux wheels can omit the upstream Git string. Pin the verified shared library itself.
    expected = {
        "linux": "0c3fd4bd10ef9ab07a60e917e93bf7cc11b65795f0d56b3f92584623801155a8",
        "darwin": "7d3d895a418b6ccb4829ccf62c62004ee95135dfe4692e52501bd7dd8d3491d1",
    }
    location = xllamacpp.xllamacpp.__file__
    if xllamacpp.__version__ != "2026.12.13007" or c.sizeof(c.c_void_p) != 8:
        raise RuntimeError()
    with open(location, "rb") as binary:
        if hashlib.file_digest(binary, "sha256").hexdigest() != expected.get(sys.platform):
            raise RuntimeError()
    lib = c.CDLL(location)
    i, u, b, p, f, z, s = (
        c.c_int32,
        c.c_uint32,
        c.c_bool,
        c.c_void_p,
        c.c_float,
        c.c_size_t,
        c.c_char_p,
    )

    def fields(typ, names):
        return [(name, typ) for name in names.split()]

    class MP(c.Structure):
        _fields_ = (
            fields(p, "devices tensor_buft_overrides")
            + fields(i, "n_gpu_layers split_mode load_mode lazy_mode main_gpu")
            + fields(p, "tensor_split progress_callback progress_callback_user_data kv_overrides")
            + fields(b, "vocab_only check_tensors use_extra_bufts no_host no_alloc load_mtp")
        )

    class CP(c.Structure):
        _fields_ = (
            fields(
                u, "n_ctx n_batch n_ubatch n_seq_max n_rs_seq n_outputs_max n_outputs_max_per_seq"
            )
            + fields(
                i,
                "n_threads n_threads_batch ctx_type rope_scaling_type pooling_type attention_type flash_attn_type",
            )
            + fields(
                f,
                "rope_freq_base rope_freq_scale yarn_ext_factor yarn_attn_factor yarn_beta_fast yarn_beta_slow",
            )
            + fields(u, "yarn_orig_ctx")
            + fields(p, "cb_eval cb_eval_user_data")
            + fields(i, "type_k type_v")
            + fields(z, "moe_cache_size")
            + fields(f, "moe_cache_cpu_share")
            + fields(p, "abort_callback abort_callback_data")
            + fields(b, "embeddings offload_kqv no_perf op_offload swa_full kv_unified")
            + fields(p, "samplers")
            + fields(z, "n_samplers")
            + fields(p, "ctx_other")
        )

    class Batch(c.Structure):
        _fields_ = fields(i, "n_tokens") + fields(p, "token embd pos n_seq_id seq_id logits")

    def bind(name, ret, *args):
        method = getattr(lib, "llama_" + name)
        method.restype = ret
        method.argtypes = list(args)
        return method

    backend_init = bind("backend_init", None)
    backend_free = bind("backend_free", None)
    model_default_params = bind("model_default_params", MP)
    context_default_params = bind("context_default_params", CP)
    model_load_from_file = bind("model_load_from_file", p, s, MP)
    model_get_vocab = bind("model_get_vocab", p, p)
    init_from_model = bind("init_from_model", p, p, CP)
    model_free = bind("model_free", None, p)
    free = bind("free", None, p)
    tokenize = bind("tokenize", i, p, s, i, p, i, b, b)
    batch_get_one = bind("batch_get_one", Batch, p, i)
    decode = bind("decode", i, p, Batch)
    sampler_init_greedy = bind("sampler_init_greedy", p)
    sampler_sample = bind("sampler_sample", i, p, p, i)
    sampler_free = bind("sampler_free", None, p)
    vocab_is_eog = bind("vocab_is_eog", b, p, i)
    token_to_piece = bind("token_to_piece", i, p, i, p, i, i, b)
    if (c.sizeof(MP), c.sizeof(CP), c.sizeof(Batch)) != (80, 176, 56):
        raise RuntimeError()
    model = ctx = sampler = None
    backend_init()
    try:
        mp = model_default_params()
        mp.use_extra_bufts = False
        mp.n_gpu_layers, mp.load_mode, mp.lazy_mode = 0, 1, 0
        cp = context_default_params()
        cp.n_threads = cp.n_threads_batch = 2
        cp.offload_kqv = cp.op_offload = False
        cp.n_ctx, cp.n_batch, cp.n_ubatch, cp.n_seq_max = 1024, 32, 32, 1
        model = model_load_from_file(path, mp)
        if not model:
            raise RuntimeError()
        vocab = model_get_vocab(model)
        if not vocab:
            raise RuntimeError()
        text = (
            "<|im_start|>system\n"
            + system
            + "<|im_end|>\n<|im_start|>user\n"
            + prompt
            + "<|im_end|>\n<|im_start|>assistant\n"
        ).encode()
        tokens = (i * 1024)()
        count = tokenize(vocab, text, len(text), tokens, 1024, False, True)
        if not 0 < count <= 904:
            raise ValueError()
        ctx = init_from_model(model, cp)
        sampler = sampler_init_greedy()
        if not ctx or not sampler:
            raise RuntimeError()
        for start in range(0, count, 32):
            batch = batch_get_one(c.byref(tokens, 4 * start), min(32, count - start))
            if decode(ctx, batch) != 0:
                raise RuntimeError()
        generated = bytearray()
        truncated, out = True, 0
        for _ in range(120):
            token = sampler_sample(sampler, ctx, -1)
            if token < 0:
                raise RuntimeError()
            if vocab_is_eog(vocab, token):
                truncated = False
                break
            piece = c.create_string_buffer(1024)
            size = token_to_piece(vocab, token, piece, len(piece), 0, False)
            if size < 0 or size > len(piece):
                raise RuntimeError()
            generated.extend(piece.raw[:size])
            out += 1
            if out == 120:
                break
            next_token = i(token)
            if decode(ctx, batch_get_one(c.byref(next_token), 1)) != 0:
                raise RuntimeError()
        content = generated.decode("utf-8", "ignore" if truncated else "strict").strip()
        if not content:
            raise RuntimeError()
        return dict(content=content, input_tokens=count, output_tokens=out, truncated=truncated)
    finally:
        if sampler:
            sampler_free(sampler)
        if ctx:
            free(ctx)
        if model:
            model_free(model)
        backend_free()


if __name__ == "__main__":
    # Isolate all native-library output from the single JSON reply and discard diagnostics.
    reply = os.dup(1)
    with open(os.devnull, "wb") as sink:
        os.dup2(sink.fileno(), 1)
        os.dup2(sink.fileno(), 2)
    try:
        answer = run()
        with os.fdopen(reply, "wb") as pipe:
            pipe.write(json.dumps(answer, ensure_ascii=False).encode("utf-8") + b"\n")
    except Exception:
        sys.exit(1)

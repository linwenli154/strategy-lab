"""One offline inference in the optional MLX environment. JSON on stdin/stdout."""
import hashlib
import json
from pathlib import Path
import sys


def answer(messages):
    import mlx_lm
    from mlx_lm.sample_utils import make_sampler

    # Identify the actual loaded weights, not just the requested model name.
    folder = Path('model').resolve()
    with (folder / 'model.safetensors').open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != '0e86d9677e519323849eac1bc272caae88567a481ff188c431f70be543d9995f':
            raise ValueError('Model checksum mismatch')
    model, tokenizer = mlx_lm.load(str(folder), tokenizer_config={'trust_remote_code': False})
    prompt = tokenizer.apply_chat_template(messages, tokenize=True, add_generation_prompt=True,
                                           enable_thinking=False)
    if len(prompt) > 16384:
        return {'error': 'input_limit'}
    chunks = []
    for event in mlx_lm.stream_generate(model, tokenizer, prompt=prompt,
                                        sampler=make_sampler(temp=0), max_tokens=896):
        chunks.append(event.text)
    return dict(model='mlx-community/Qwen3-1.7B-4bit', text=''.join(chunks),
                prompt_tokens=event.prompt_tokens, completion_tokens=event.generation_tokens,
                finish_reason=event.finish_reason)


if __name__ == '__main__':
    print(json.dumps(answer(json.load(sys.stdin)), ensure_ascii=False))

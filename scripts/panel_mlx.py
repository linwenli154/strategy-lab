"""One private offline MLX request. Only the pinned local builds below can run."""
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1] / 'output' / 'dev'
# Generated once from verified local config/tokenizer files and pinned LFS digests.
BUILDS = {'mlx-community/Qwen3-1.7B-4bit': {'family': 'Qwen3',
                                   'directory': 'day05-mlx/model',
                                   'revision': '3b1b1768f8f8cf8351c712464f906e86c2b8269e',
                                   'files': {'model.safetensors': '0e86d9677e519323849eac1bc272caae88567a481ff188c431f70be543d9995f',
                                             'added_tokens.json': 'c0284b582e14987fbd3d5a2cb2bd139084371ed9acbae488829a1c900833c680',
                                             'config.json': '507a6701220524eb8b283425bf0856a9ae4f21f4052e563896ddd668994b1dc7',
                                             'merges.txt': '8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5',
                                             'model.safetensors.index.json': '1e3058d4ba4b04e4de35b74467725cbef90ff022198404218e48f21adc9cfa15',
                                             'special_tokens_map.json': '76862e765266b85aa9459767e33cbaf13970f327a0e88d1c65846c2ddd3a1ecd',
                                             'tokenizer.json': 'aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4',
                                             'tokenizer_config.json': '253153d0738ceb4c668d2eff957714dd2bea0b56de772a9fdccd96cbf517e6a0',
                                             'vocab.json': 'ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910'}},
 'mlx-community/gemma-3-1b-it-4bit': {'family': 'Gemma 3',
                                      'directory': 'day09-mlx/gemma',
                                      'revision': '2d44e83dc9e80843d22fb941d3d699a0b1351aa6',
                                      'files': {'model.safetensors': '229f1dfe07d60d4af01e7b2e356b3d33f00c2c1c1b02394d7b3a70e6700405de',
                                                'added_tokens.json': '50b2f405ba56a26d4913fd772089992252d7f942123cc0a034d96424221ba946',
                                                'config.json': '8a92da3198f0d46af9d13b81f70950d3a673ddc2b2569fc3ea0d029cc3f9bf9e',
                                                'model.safetensors.index.json': 'b479eca1f14de16218fc5f45aa270d008944cd3f261f78e90f9b718c8857faef',
                                                'preprocessor_config.json': 'f688d6bb20c5017601c4011de7ca656da8485b540b05013efdaf986c0fcc918d',
                                                'special_tokens_map.json': '2f7b0adf4fb469770bb1490e3e35df87b1dc578246c5e7e6fc76ecf33213a397',
                                                'tokenizer.json': '4667f2089529e8e7657cfb6d1c19910ae71ff5f28aa7ab2ff2763330affad795',
                                                'tokenizer.model': '1299c11d7cf632ef3b4e11937501358ada021bbdf7c47638d13c0ee982f2e79c',
                                                'tokenizer_config.json': 'bfe25c2735e395407beb78456ea9a6984a1f00d8c16fa04a8b75f2a614cf53e1'}},
 'mlx-community/Llama-3.2-3B-Instruct-4bit': {'family': 'Llama 3.2',
                                              'directory': 'day09-mlx/third',
                                              'revision': '7f0dc925e0d0afb0322d96f9255cfddf2ba5636e',
                                              'files': {'model.safetensors': 'd75e1ee0ea653cc5b76191ec934c7c0d568e94d4e47846619f1f4bc715b7b265',
                                                        'config.json': 'c546925585e48f43890d9dc5150df4fec73dd3780d92961c5ace451934cc4cd6',
                                                        'model.safetensors.index.json': '2ef31fa0b9dcda01f87835851d5e1d5a39ab6258ae618af6ea864c3747e556e4',
                                                        'special_tokens_map.json': '6f38c73729248f6c127296386e3cdde96e254636cc58b4169d3fd32328d9a8ec',
                                                        'tokenizer.json': '6b9e4e7fb171f92fd137b777cc2714bf87d11576700a1dcd7a399e7bbe39537b',
                                                        'tokenizer_config.json': '022d5ae3df4737998ab97d8f31ac2bcb4c06dd8ebe5a8aba2b4aceef1e5ea7d3'}}}


def identities():
    return [dict(model=name, family=b['family'], revision=b['revision'],
                 weight_sha256=b['files']['model.safetensors']) for name, b in BUILDS.items()]


def ready():
    return all((ROOT / b['directory'] / f).is_file() for b in BUILDS.values() for f in b['files'])


def checked_folder(spec):
    folder = ROOT / spec['directory']
    if set(folder.glob('*.safetensors')) != {folder / 'model.safetensors'}:
        raise ValueError('Unexpected weights')
    for name, expected in spec['files'].items():
        with (folder / name).open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
                raise ValueError('Local build mismatch')
    return folder


def letter_sampler(tokenizer, count):
    """Select the most likely next letter among listed evidence IDs or review options."""
    import mlx.core as mx
    if type(count) is not int or not 1 <= count <= 16:
        raise ValueError('Invalid candidate count')
    tokens = [tokenizer.encode(chr(65+i), add_special_tokens=False) for i in range(count)]
    if not all(len(t) == 1 for t in tokens) or len({t[0] for t in tokens}) != count:
        raise ValueError('Invalid letter tokens')
    ids = mx.array([t[0] for t in tokens])
    return lambda logits: mx.take(ids, mx.argmax(mx.take(logits, ids, axis=-1), axis=-1))


def answer(request):
    import mlx_lm
    from mlx_lm.sample_utils import make_sampler
    name = request['model']
    spec = BUILDS[name]
    folder = checked_folder(spec)
    model, tokenizer = mlx_lm.load(str(folder), tokenizer_config={'trust_remote_code': False})
    if spec['family'] == 'Gemma 3':
        tokenizer.add_eos_token('<end_of_turn>')
    prompt = tokenizer.apply_chat_template(request['messages'], tokenize=True,
                                          add_generation_prompt=True, enable_thinking=False)
    if len(prompt) > 16384:
        return {'error': 'input_limit'}
    select = request['phase'] in ('select','vote')
    sampler = letter_sampler(tokenizer, request['options']) if select else make_sampler(temp=0)
    chunks = []
    for event in mlx_lm.stream_generate(model, tokenizer, prompt=prompt, sampler=sampler,
                                        max_tokens=1 if select else 512):
        chunks.append(event.text)
    text = ''.join(chunks).strip()
    reason = event.finish_reason
    # The selection protocol is exactly one token. A long analysis never gets this exemption.
    if select and event.generation_tokens == 1 and len(text) == 1 and 0 <= ord(text)-65 < request['options']:
        reason = 'choice'
    return dict(model=name, text=text, revision=spec['revision'],
                weight_sha256=spec['files']['model.safetensors'],
                prompt_tokens=event.prompt_tokens, completion_tokens=event.generation_tokens,
                finish_reason=reason)


if __name__ == '__main__':
    print(json.dumps(answer(json.load(sys.stdin)), ensure_ascii=False))

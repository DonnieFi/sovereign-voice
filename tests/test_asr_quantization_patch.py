"""Exercise the actual wrapper parser/load call without loading ONNX models."""
import argparse
import ast
import sys
from types import SimpleNamespace

import pytest

def parse_and_load(source, argv, monkeypatch):
    tree = ast.parse(source)
    main = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'main')
    parser_body = []
    for statement in main.body:
        parser_body.append(statement)
        if isinstance(statement, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'args'
                                                     for t in statement.targets):
            break
    parser_body.append(ast.Return(value=ast.Name(id='args', ctx=ast.Load())))
    fn = ast.FunctionDef(name='parse', args=ast.arguments(posonlyargs=[], args=[], kwonlyargs=[],
        kw_defaults=[], defaults=[]), body=parser_body, decorator_list=[])
    namespace = {'argparse': argparse, 'DEFAULT_ENDPOINT_MS': 500}
    module = ast.fix_missing_locations(ast.Module(body=[fn], type_ignores=[]))
    exec(compile(module, '<actual-wrapper-parser>', 'exec'), namespace)
    monkeypatch.setattr(sys, 'argv', ['wrapper', *argv])
    args = namespace['parse']()
    load = next(n for n in ast.walk(main) if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
        and n.func.value.id == 'onnx_asr' and n.func.attr == 'load_model')
    called = []
    namespace.update(args=args, model_id='model', providers=['CPUExecutionProvider'],
        sess_options='unchanged', onnx_asr=SimpleNamespace(load_model=lambda *a, **kw: called.append((a, kw))))
    eval(compile(ast.Expression(load), '<actual-wrapper-load>', 'eval'), namespace)
    return called[0]


def test_original_wrapper_cannot_select_existing_int8(monkeypatch, original_asr):
    with pytest.raises(SystemExit) as error:
        parse_and_load(original_asr, ['--quantization', 'int8'], monkeypatch)
    assert error.value.code == 2


@pytest.mark.parametrize('flags,expected', [([], None), (['--quantization', 'none'], None),
                                         (['--quantization', 'int8'], 'int8')])
def test_supported_quantization_reaches_real_load_call(patched_asr, monkeypatch, flags, expected):
    args, kwargs = parse_and_load(patched_asr, flags, monkeypatch)
    assert args == ('model',)
    assert kwargs == {'path': '/opt/wyoming-onnx-asr/data/models', 'quantization': expected,
                      'providers': ['CPUExecutionProvider'], 'sess_options': 'unchanged'}


def test_unknown_quantization_is_rejected_before_load(patched_asr, monkeypatch):
    with pytest.raises(SystemExit) as error:
        parse_and_load(patched_asr, ['--quantization', 'made-up'], monkeypatch)
    assert error.value.code == 2

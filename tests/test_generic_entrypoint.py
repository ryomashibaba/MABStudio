"""No GUI, private binding, model service or world I/O in these entry tests."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app.generic_generation import (MODEL, format_generic_brief, validate_generic_brief,
                                    normalize_xyz, build_args, prepare_generic)


class BriefTests(unittest.TestCase):
    def test_short_requests_all_domains(self):
        for request in ('山', '洞窟', '宇宙船', '竜', '彫刻', '家', '浮島と街', '🚀'):
            with self.subTest(request=request):
                result = format_generic_brief(request)
                self.assertEqual(result, '作りたい作品：' + request)
                self.assertEqual(validate_generic_brief(result), result)

    def test_short_revision(self):
        self.assertEqual(format_generic_brief('赤くして', revision=True), '現在の作品への修正指示：赤くして')

    def test_long_request_preserved(self):
        request = '浮島に洞窟と自然の滝を作ってください。'
        self.assertEqual(format_generic_brief(request), request)
        self.assertEqual(format_generic_brief('  '+request+'\n'), request)

    def test_utf16_limits(self):
        self.assertEqual(format_generic_brief('🚀'*4000), '🚀'*4000)
        self.assertEqual(format_generic_brief('🚀'*4), '🚀'*4)
        for prompt in ('🚀'*4001, 'あ'*8001, '\ud800', 'bad\x00text', ' ', None):
            with self.subTest(prompt=repr(prompt)[:20]), self.assertRaises(ValueError):
                format_generic_brief(prompt)
        with self.assertRaises(ValueError): validate_generic_brief('あ'*8000+'追加制約')

    def test_xyz_safe_integer_string(self):
        self.assertEqual(normalize_xyz('9007199254740991','8','128')['width'],9007199254740991)
        for bad in ('9007199254740992','7','1.2',True):
            with self.subTest(bad=bad), self.assertRaises(ValueError): normalize_xyz(bad,8,8)

    def test_preflight_never_probes_runtime(self):
        for prompt,model,bounds in [('x',MODEL,normalize_xyz(8,8,8)),
                                    ('valid prompt','other',normalize_xyz(8,8,8)),
                                    ('valid prompt',MODEL,dict(width=7,height=8,depth=8))]:
            with patch('app.generic_generation._runtime_environment') as runtime, \
                 patch('app.generic_generation.subprocess.run') as run:
                with self.assertRaises(ValueError):
                    prepare_generic(node_exe='never-run',prompt=prompt,model=model,bounds=bounds)
                runtime.assert_not_called()
                run.assert_not_called()

    def test_cli_receives_exact_formatted_brief(self):
        prompt = format_generic_brief('山')
        args = build_args(prompt,MODEL,normalize_xyz(40,20,50),Path('fixture'))
        self.assertEqual(args[args.index('--prompt')+1],prompt)
        self.assertEqual(args[-2:],['--bounds','40,20,50'])


class RouteTests(unittest.TestCase):
    def setUp(self):
        source=(Path(__file__).resolve().parents[1]/'app/main.py').read_text(encoding='utf-8')
        tree=ast.parse(source)
        studio=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='Studio')
        methods=[n for n in studio.body if isinstance(n,ast.FunctionDef) and n.name in ('generate','_submit_prompt_shortcut')]
        assert len(methods)==2
        self.ns={'messagebox':Mock(),'V11_STUDIO_MODEL':MODEL}
        exec(compile(ast.Module(body=methods,type_ignores=[]),'studio-entrypoints','exec'),self.ns)
        self.fake=SimpleNamespace(busy=False,pending_revision=None,
            prompt_mode=Mock(),prompt=Mock(),llm_provider=Mock(),model=Mock(),
            manager=SimpleNamespace(active_path=Path('fixture-engine')),
            _generate_v11_studio_new=Mock(),generic_prepare_btn=Mock(),revise_btn=Mock(),generate_btn=Mock())
        self.fake.prompt_mode.get.return_value='new'
        self.fake.prompt.get.return_value='日本語の建築依頼です。'
        self.fake.model.get.return_value=MODEL
        self.fake.llm_provider.get.return_value='Ollama'

    def test_shortcut_creation_is_generic(self):
        self.assertEqual(self.ns['_submit_prompt_shortcut'](self.fake,None),'break')
        self.fake.generic_prepare_btn.invoke.assert_called_once_with()
        self.fake.generate_btn.invoke.assert_not_called()
        self.fake.revise_btn.invoke.assert_not_called()

    def test_shortcut_revision_is_revision(self):
        self.fake.prompt_mode.get.return_value='revise'
        self.ns['_submit_prompt_shortcut'](self.fake,None)
        self.fake.revise_btn.invoke.assert_called_once_with()
        self.fake.generic_prepare_btn.invoke.assert_not_called()
        self.fake.generate_btn.invoke.assert_not_called()

    def test_explicit_architecture_route(self):
        self.ns['generate'](self.fake)
        self.fake._generate_v11_studio_new.assert_called_once_with('日本語の建築依頼です。',MODEL)

    def test_architecture_cannot_start_in_revision_mode(self):
        self.fake.prompt_mode.get.return_value='revise'
        self.ns['generate'](self.fake)
        self.fake._generate_v11_studio_new.assert_not_called()
        self.ns['messagebox'].showinfo.assert_called_once()

    def test_busy_and_wrong_model_cannot_dispatch(self):
        self.fake.busy=True
        self.ns['generate'](self.fake)
        self.fake.busy=False
        self.fake.model.get.return_value='unknown'
        self.ns['generate'](self.fake)
        self.fake._generate_v11_studio_new.assert_not_called()


if __name__=='__main__': unittest.main()

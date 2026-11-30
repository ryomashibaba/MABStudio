import unittest
from unittest.mock import patch
from app.core import StudioError
from app.model_catalog import parse_ollama_catalog, read_model_catalog, describe_model


class ModelCatalogTests(unittest.TestCase):
    def test_metadata_is_not_memory_estimate(self):
        data = {'models': [{'name':'qwen3:14b','size':9276198565,
            'details':{'parameter_size':'14.8B','quantization_level':'Q4_K_M'}}]}
        catalog = parse_ollama_catalog(data)
        self.assertEqual(catalog['qwen3:14b']['sizeBytes'],9276198565)
        text = describe_model('Ollama','qwen3:14b',catalog)
        self.assertIn('14.8B / Q4_K_M / ファイル 9.3 GB',text)
        self.assertIn('実行条件は別途確認',text)
        self.assertNotIn('VRAM',text)

    def test_unknown_and_conflicting_metadata(self):
        catalog = parse_ollama_catalog({'models':[
            {'name':'model:a','size':True,'details':None},
            {'name':'model:b','size':123},
            {'name':'model:b','size':456},
            {'name':'bad\nname','size':50}, None]})
        self.assertEqual(set(catalog),{'model:a','model:b'})
        for entry in catalog.values():
            self.assertIsNone(entry['sizeBytes'])
        self.assertIn('未対応・未検証',describe_model('Ollama','model:a',catalog))
        with self.assertRaises(StudioError):
            parse_ollama_catalog({'models':None})

    def test_read_only_ollama(self):
        with patch('app.model_catalog._local_model_json',
                   return_value={'models':[{'name':'qwen3:14b'}]}) as call:
            self.assertIn('qwen3:14b',read_model_catalog('Ollama'))
            call.assert_called_once_with('/api/tags',provider='Ollama',timeout=5)

    def test_lm_studio_existing_listing_and_no_fake_support(self):
        with patch('app.model_catalog.llm_models',return_value=['qwen3:14b','local-model']) as call:
            catalog = read_model_catalog('LM Studio')
            self.assertEqual(catalog,{'qwen3:14b':{},'local-model':{}})
            call.assert_called_once_with('LM Studio')
        self.assertIn('未対応・未検証',describe_model('LM Studio','qwen3:14b',catalog))
        self.assertIn('情報なし',describe_model('LM Studio','local-model',catalog))


if __name__ == '__main__':
    unittest.main()

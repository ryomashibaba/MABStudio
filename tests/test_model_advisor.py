import subprocess
import unittest
from unittest.mock import patch
from app.model_advisor import (GIB, MIB, compare_models, default_installed_model,
                               hardware_text, inspect_hardware, parse_nvidia_memory)


class AdvisorTests(unittest.TestCase):
    def test_gpu_rows(self):
        rows = parse_nvidia_memory('1, 8192, 2000\n0, 16384, 12000\nN/A, 500, 200\n2, 10, 11')
        self.assertEqual(rows, [dict(index=0,totalBytes=16384*MIB,freeBytes=12000*MIB),
                                dict(index=1,totalBytes=8192*MIB,freeBytes=2000*MIB)])

    def test_duplicate_gpu_index_unknown(self):
        self.assertEqual(parse_nvidia_memory('0, 8192, 1000\n0, 8192, 2000'), [])

    def test_default_baseline_not_first_small_model(self):
        self.assertEqual(default_installed_model('Ollama',['small','qwen3:14b']), 'qwen3:14b')
        self.assertEqual(default_installed_model('Ollama',['small']), '')
        self.assertEqual(default_installed_model('LM Studio',['qwen3:14b']), '')

    def test_no_sum_of_gpu_memory(self):
        hardware = dict(nvidiaDevices=[dict(totalBytes=8*GIB,freeBytes=7*GIB)]*2)
        result = compare_models('Ollama',{'large':dict(sizeBytes=12*GIB)},hardware)
        self.assertIn('> 単体GPU総VRAM',result[0]['comparison'])
        self.assertFalse(result[0]['baseline'])

    def test_baseline_and_file_comparison(self):
        hardware = dict(nvidiaDevices=[dict(totalBytes=16*GIB,freeBytes=8*GIB)])
        rows = compare_models('Ollama',{'tiny':dict(sizeBytes=2*GIB),
            'qwen3:14b':dict(sizeBytes=9*GIB),'large':dict(sizeBytes=20*GIB),
            'unknown':{}},hardware)
        self.assertEqual([r['name'] for r in rows],['qwen3:14b','tiny','large','unknown'])
        self.assertIn('タグ一致のみ',rows[0]['route'])
        self.assertIn('空きVRAM',rows[0]['comparison'])
        self.assertIn('動作未保証',rows[1]['comparison'])
        self.assertIn('品質未測定',rows[1]['route'])
        self.assertEqual(rows[-1]['comparison'],'比較不可')

    def test_lm_studio_no_false_route(self):
        row = compare_models('LM Studio',{'qwen3:14b':{}}, {})[0]
        self.assertFalse(row['baseline'])
        self.assertEqual(row['comparison'],'比較不可')

    def test_cpu_only_compares_ram_without_claiming_gpu_fit(self):
        rows = compare_models('Ollama', {
            'small': dict(sizeBytes=4*GIB), 'qwen3:14b': dict(sizeBytes=9*GIB),
            'large': dict(sizeBytes=20*GIB), 'unknown': {}},
            dict(ramTotal=16*GIB, ramFree=6*GIB))
        by_name = {row['name']: row for row in rows}
        self.assertEqual(by_name['small']['ramComparison'], '空きRAMとの差 +2.0 GiB（動作未保証）')
        self.assertEqual(by_name['qwen3:14b']['ramComparison'], '空きRAMより 3.0 GiB大')
        self.assertEqual(by_name['large']['ramComparison'], '容量 > RAM総量')
        self.assertEqual(by_name['unknown']['ramComparison'], '比較不可')
        self.assertTrue(all(row['comparison'] == '比較不可' for row in rows))
        self.assertEqual(rows[0]['name'], 'qwen3:14b')

    def test_ram_and_vram_not_combined(self):
        row = compare_models('Ollama', {'large': dict(sizeBytes=10*GIB)},
            dict(ramTotal=8*GIB, ramFree=7*GIB,
                 nvidiaDevices=[dict(totalBytes=8*GIB, freeBytes=7*GIB)]))[0]
        self.assertEqual(row['ramComparison'], '容量 > RAM総量')
        self.assertIn('> 単体GPU総VRAM', row['comparison'])
        self.assertFalse(row['baseline'])

    def test_missing_and_invalid_memory_values_remain_unknown(self):
        catalog = {'model': dict(sizeBytes=GIB)}
        for hw in ({}, dict(ramTotal=8*GIB, ramFree=True),
                   dict(ramTotal=8*GIB, ramFree=9*GIB)):
            row = compare_models('Ollama', catalog, hw)[0]
            self.assertEqual(row['ramComparison'], '空きRAM不明')
        row = compare_models('Ollama', catalog,
            dict(nvidiaDevices=[dict(totalBytes=8*GIB, freeBytes=None)]))[0]
        self.assertEqual(row['comparison'], '空きVRAM不明')

    def test_readonly_probe_no_gpu(self):
        with patch('app.model_advisor.memory_snapshot',return_value=(32*GIB,12*GIB)), \
             patch('app.model_advisor.shutil.which',return_value=None), \
             patch('app.model_advisor.subprocess.run') as run:
            info=inspect_hardware()
            run.assert_not_called()
        self.assertEqual(info['ramFree'],12*GIB)
        self.assertIn('他社GPU',hardware_text(info))

    def test_probe_timeout(self):
        with patch('app.model_advisor.memory_snapshot',return_value=(None,None)), \
             patch('app.model_advisor.shutil.which',return_value='nvidia-smi'), \
             patch('app.model_advisor.subprocess.run',side_effect=subprocess.TimeoutExpired('nvidia-smi',4)):
            info=inspect_hardware()
        self.assertEqual(info['nvidiaDevices'],[])
        self.assertIn('不明',hardware_text(info))

    def test_readonly_probe_command(self):
        with patch('app.model_advisor.memory_snapshot',return_value=(32*GIB,12*GIB)), \
             patch('app.model_advisor.shutil.which',return_value='nvidia-smi'), \
             patch('app.model_advisor.subprocess.run',return_value=subprocess.CompletedProcess([],0,'0, 16384, 12000','')) as run:
            info=inspect_hardware()
        self.assertEqual(info['nvidiaDevices'][0]['freeBytes'],12000*MIB)
        self.assertEqual(run.call_args.args[0],['nvidia-smi','--query-gpu=index,memory.total,memory.free','--format=csv,noheader,nounits'])
        self.assertEqual(run.call_args.kwargs['timeout'],4)


if __name__ == '__main__': unittest.main()

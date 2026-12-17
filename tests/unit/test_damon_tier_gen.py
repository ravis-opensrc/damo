#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""Unit tests for tools/damon_tier_gen.py."""
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '../..'))
sys.path.insert(0, os.path.join(ROOT, 'src'))
sys.path.insert(0, os.path.join(ROOT, 'tools'))

import _damo_fs
import _damon
import _damon_report
import _damon_sysfs
import damon_tier_gen as gen


class TestDamonTierGen(unittest.TestCase):
    def test_paddr_perf_probe_attaches_hw_sample_filter_and_positive_goals(self):
        cfg = gen.build_config(
            hotness_str='ibs:1',
            near_node=0,
            far_node=1,
            local_pa_start=0x100000000,
            local_pa_end=0x200000000,
            far_pa_start=0x400000000,
            far_pa_end=0x500000000,
            bw_cutoff_mbps=50000,
            filter_producer_id=17)

        ctx = cfg['kdamonds'][0]['contexts'][0]
        probes = ctx['probes']
        self.assertEqual(len(probes), 1)
        self.assertEqual(probes[0]['preps'], [])
        filters = probes[0]['filters']
        self.assertEqual(len(filters), 1)
        self.assertEqual(filters[0]['filter_type'], 'report_made')
        self.assertIs(filters[0]['matching'], True)
        self.assertIs(filters[0]['allow'], True)
        self.assertEqual(filters[0]['filter_report_type'], 'hw_sample')
        self.assertEqual(filters[0]['filter_producer_id'], 17)

        producers = cfg.get('report_producers')
        self.assertIsNotNone(producers)
        self.assertEqual(len(producers), 1)
        self.assertEqual(producers[0]['state'], 'on')
        self.assertEqual(producers[0]['report_type'], 'hw_sample')
        pe = producers[0]['perf_event']
        self.assertEqual(pe['sample_period'], 262144)
        self.assertEqual(pe['sample_phys_addr'], 1)
        self.assertNotIn('prep_action', producers[0])

        # Verify round-trip through damo parsers
        kds = [_damon.Kdamond.from_kvpairs(k) for k in cfg['kdamonds']]
        self.assertEqual(len(kds), 1)
        prods = [_damon_report.Producer.from_kvpairs(p) for p in producers]
        self.assertEqual(len(prods), 1)
        self.assertEqual(prods[0].perf_event.sample_period, 262144)

        schemes = ctx['schemes']
        self.assertEqual(len(schemes), 2)
        for s in schemes:
            for g in s['quotas']['goals']:
                self.assertGreaterEqual(int(g['target_value']), 1)
            self.assertEqual(s['filters'][0]['filter_type'], 'probe_hits_wsum')
            self.assertIs(s['filters'][0]['matching'], False)
            self.assertIs(s['filters'][0]['allow'], False)
            self.assertEqual(int(s['filters'][0]['probe_hits_wsum_range'][0]), 1)
            self.assertEqual(s['filters'][1]['filter_type'], 'addr')

        self.assertEqual(cfg['auto_tier']['stable_window_ms'], 5000)
        self.assertEqual(cfg['auto_tier']['tolerance_bp'], 200)

    def test_sparse_interleaved_node_blocks_do_not_enclose_other_node(self):
        tmp = tempfile.mkdtemp(prefix='damo_tier_gen_test_')
        orig_node_root = gen._SYSFS_NODE_ROOT
        orig_mem_root = gen._SYSFS_MEMORY_ROOT
        try:
            node_root = os.path.join(tmp, 'node')
            mem_root = os.path.join(tmp, 'memory')
            os.makedirs(mem_root)
            with open(os.path.join(mem_root, 'block_size_bytes'), 'w') as f:
                f.write('8000000\n')
            for nid, blks in ((0, (0, 1, 8, 9)), (1, (4, 5))):
                nd = os.path.join(node_root, 'node%d' % nid)
                os.makedirs(nd)
                for b in blks:
                    os.makedirs(os.path.join(nd, 'memory%d' % b))

            gen._SYSFS_NODE_ROOT = node_root
            gen._SYSFS_MEMORY_ROOT = mem_root

            near, far = gen.read_pa_ranges(near_node=0, far_node=1)
            bs = 0x8000000
            self.assertEqual(near, [(4096, 2 * bs), (8 * bs, 10 * bs)])
            self.assertEqual(far, [(4 * bs, 6 * bs)])
        finally:
            gen._SYSFS_NODE_ROOT = orig_node_root
            gen._SYSFS_MEMORY_ROOT = orig_mem_root
            shutil.rmtree(tmp, ignore_errors=True)

    def test_pebs_emits_report_producers_and_empty_preps(self):
        cfg = gen.build_config(
            hotness_str='pebs:1',
            pids=[1234],
            near_node=0,
            far_node=1,
            bw_cutoff_mbps=50000)
        probes = cfg['kdamonds'][0]['contexts'][0]['probes']
        self.assertEqual(len(probes), 1)
        self.assertEqual(probes[0]['preps'], [])
        producers = cfg.get('report_producers')
        self.assertIsNotNone(producers)
        self.assertEqual(len(producers), 1)
        self.assertEqual(producers[0]['state'], 'on')
        self.assertEqual(producers[0]['report_type'], 'hw_sample')
        pe = producers[0]['perf_event']
        self.assertEqual(pe['freq'], 1)
        self.assertEqual(pe['sample_freq'], 5003)
        self.assertEqual(pe['config'], 0x20d1)

    def test_pte_emits_no_report_producers(self):
        cfg = gen.build_config(
            hotness_str='pte:1',
            pids=[1234],
            near_node=0,
            far_node=1,
            bw_cutoff_mbps=50000)
        self.assertNotIn('report_producers', cfg)
        probes = cfg['kdamonds'][0]['contexts'][0]['probes']
        self.assertEqual(probes[0]['preps'], [])
        self.assertEqual(probes[0]['filters'], [])

    def test_chmu_promote_mode_generates_clean_cxl_hot_promotion_config(self):
        cfg = gen.build_chmu_promote_config(
            near_node=0,
            far_node=1,
            chmu_pmu_type=14,
            chmu_sample_period=256,
            local_pa_start=0x100000000,
            local_pa_end=0x200000000,
            far_pa_start=0x400000000,
            far_pa_end=0x500000000)

        self.assertNotIn('auto_tier', cfg)
        producers = cfg['report_producers']
        self.assertEqual(len(producers), 1)
        self.assertEqual(producers[0]['state'], 'on')
        self.assertEqual(producers[0]['report_type'], 'hw_sample')
        pe = producers[0]['perf_event']
        self.assertEqual(pe['type'], 14)
        self.assertEqual(pe['config'], 0x800009018)
        self.assertEqual(pe['sample_period'], 256)
        self.assertIs(pe['single_instance'], True)
        self.assertNotIn('hot_record', pe)

        # Explicit --chmu-config override still works
        cfg_override = gen.build_chmu_promote_config(
            near_node=0,
            far_node=1,
            chmu_pmu_type=14,
            chmu_config=0x101,
            far_pa_start=0x400000000,
            far_pa_end=0x500000000)
        self.assertEqual(
            cfg_override['report_producers'][0]['perf_event']['config'], 0x101)

        self.assertEqual(len(cfg['kdamonds']), 1)
        ctx = cfg['kdamonds'][0]['contexts'][0]
        self.assertEqual(ctx['ops'], 'paddr')
        self.assertEqual(len(ctx['probes']), 1)
        self.assertEqual(ctx['probes'][0]['weight'], 1)
        self.assertEqual(ctx['probes'][0]['preps'], [])
        pfilt = ctx['probes'][0]['filters'][0]
        self.assertEqual(pfilt['filter_type'], 'report_made')
        self.assertEqual(pfilt['filter_report_type'], 'hw_sample')

        self.assertEqual(len(ctx['schemes']), 1)
        scheme = ctx['schemes'][0]
        self.assertEqual(scheme['action'], 'migrate_hot')
        self.assertEqual(scheme['target_nid'], 0)
        self.assertEqual(scheme['quotas']['goals'], [])
        self.assertGreater(int(scheme['quotas']['sz_bytes']), 0)
        self.assertGreater(int(scheme['quotas']['time_ms']), 0)
        self.assertEqual(scheme['filters'][0]['filter_type'], 'probe_hits_wsum')
        self.assertEqual(int(scheme['filters'][0]['probe_hits_wsum_range'][0]), 1)
        self.assertEqual(scheme['filters'][1]['filter_type'], 'addr')
        self.assertEqual(int(scheme['filters'][1]['address_range']['start']),
                         0x400000000)
        self.assertEqual(int(scheme['filters'][1]['address_range']['end']),
                         0x500000000)

        # Round-trip through damo's native parsers
        kds = [_damon.Kdamond.from_kvpairs(k) for k in cfg['kdamonds']]
        prods = [_damon_report.Producer.from_kvpairs(p) for p in producers]
        self.assertEqual(len(kds), 1)
        self.assertEqual(kds[0].contexts[0].ops, 'paddr')
        self.assertEqual(len(prods), 1)
        self.assertEqual(prods[0].perf_event.type, 14)
        self.assertEqual(prods[0].perf_event.config, 0x800009018)
        self.assertFalse(hasattr(prods[0].perf_event, 'hot_record'))

    def test_chmu_pmu_autodetect_cxl_hmu_mem_and_fallback(self):
        tmp = tempfile.mkdtemp(prefix='damo_tier_gen_pmu_')
        orig_es_root = gen._SYSFS_EVENT_SOURCE_ROOT
        try:
            gen._SYSFS_EVENT_SOURCE_ROOT = tmp
            # Fallback to cxl_chmu when no cxl_hmu_mem* exists
            chmu_dir = os.path.join(tmp, 'cxl_chmu')
            os.makedirs(chmu_dir)
            with open(os.path.join(chmu_dir, 'type'), 'w') as f:
                f.write('15\n')
            self.assertEqual(gen.resolve_chmu_pmu_type(), 15)

            # cxl_hmu_mem0.0.0 takes precedence over cxl_chmu
            hmu_dir = os.path.join(tmp, 'cxl_hmu_mem0.0.0')
            os.makedirs(hmu_dir)
            with open(os.path.join(hmu_dir, 'type'), 'w') as f:
                f.write('11\n')
            self.assertEqual(gen.resolve_chmu_pmu_type(), 11)

            cfg = gen.build_chmu_promote_config(
                near_node=0,
                far_node=1,
                far_pa_start=0x400000000,
                far_pa_end=0x500000000)
            pe = cfg['report_producers'][0]['perf_event']
            self.assertEqual(pe['type'], 11)
            self.assertEqual(pe['config'], 0x800009018)
            self.assertNotIn('hot_record', pe)
        finally:
            gen._SYSFS_EVENT_SOURCE_ROOT = orig_es_root
            shutil.rmtree(tmp, ignore_errors=True)

    def test_chmu_promote_arm_writes_config_without_hot_record_file(self):
        cfg = gen.build_chmu_promote_config(
            near_node=0,
            far_node=1,
            chmu_pmu_type=11,
            far_pa_start=0x400000000,
            far_pa_end=0x500000000)
        prods = [_damon_report.Producer.from_kvpairs(p)
                 for p in cfg['report_producers']]

        orig_root = _damon_sysfs.sysfs_root
        orig_write = _damo_fs.write_file
        orig_dryrun_logs = _damo_fs.debug_dryrun_logs
        orig_dryrun_reads = _damo_fs.debug_dryrun_read_outputs
        _damo_fs.debug_dryrun_logs = None
        _damo_fs.debug_dryrun_read_outputs = None
        tmp = tempfile.mkdtemp(prefix='damo_tier_gen_sysfs_')
        try:
            pdir = os.path.join(tmp, 'kernel', 'mm', 'damon', 'admin',
                                'reports', 'producers')
            pe_dir = os.path.join(pdir, '0', 'perf_event')
            os.makedirs(pe_dir)
            with open(os.path.join(pdir, 'nr_producers'), 'w') as f:
                f.write('1\n')
            for name, val in (
                    ('producer_id', '1\n'),
                    ('report_type', 'user_report\n'),
                    ('producer_state', 'off\n'),
                    ('addr_start', '0\n'),
                    ('addr_end', '0\n')):
                with open(os.path.join(pdir, '0', name), 'w') as f:
                    f.write(val)
            for name in ('type', 'config', 'config1', 'config2',
                         'sample_period', 'freq', 'sample_freq',
                         'sample_phys_addr',
                         'precise_ip', 'wakeup_events',
                         'exclude_kernel', 'exclude_hv', 'single_instance'):
                with open(os.path.join(pe_dir, name), 'w') as f:
                    f.write('0\n')

            written = []

            def _record_write(filepath, content):
                written.append((os.path.relpath(filepath, pdir), content))
                return orig_write(filepath, content)

            _damon_sysfs.sysfs_root = tmp
            _damo_fs.write_file = _record_write

            ids, err = _damon_report.arm_producers(prods)
            self.assertIsNone(err)
            self.assertEqual(ids, [1])
            self.assertIn(('0/perf_event/config', str(0x800009018)), written)
            self.assertIn(('0/perf_event/single_instance', '1'), written)
            self.assertFalse(any('hot_record' in p for p, _ in written))
            self.assertFalse(os.path.exists(os.path.join(pe_dir, 'hot_record')))
        finally:
            _damo_fs.write_file = orig_write
            _damon_sysfs.sysfs_root = orig_root
            _damo_fs.debug_dryrun_logs = orig_dryrun_logs
            _damo_fs.debug_dryrun_read_outputs = orig_dryrun_reads
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()

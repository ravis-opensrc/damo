#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""Unit tests for hw_sample report producers, perf_event attrs, and filter_producer_id."""

import argparse
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../../src'))
import _damo_fs
import _damon
import _damon_args
import _damon_report
import _damon_sysfs

try:
    import yaml
    _have_yaml = True
except ImportError:
    _have_yaml = False


def _mk_fake_producers_tree(root, nr, producer_ids=None, include_optional=False):
    pdir = os.path.join(root, 'kernel', 'mm', 'damon', 'admin',
                        'reports', 'producers')
    os.makedirs(pdir, exist_ok=True)
    with open(os.path.join(pdir, 'nr_producers'), 'w') as f:
        f.write('%d\n' % nr)
    attr_files = [
            'type', 'config', 'config1', 'config2',
            'sample_period', 'freq', 'sample_freq',
            'sample_phys_addr',
            'precise_ip', 'wakeup_events',
            'exclude_kernel', 'exclude_hv', 'single_instance',
            ]
    if include_optional:
        attr_files += ['exclude_user']
    for idx in range(nr):
        d = os.path.join(pdir, '%d' % idx)
        pe = os.path.join(d, 'perf_event')
        os.makedirs(pe, exist_ok=True)
        pid = producer_ids[idx] if producer_ids else (idx + 1)
        for name, init in (
                ('producer_id', '%d\n' % pid),
                ('report_type', 'user_report\n'),
                ('producer_state', 'off\n'),
                ('addr_start', '0\n'),
                ('addr_end', '0\n')):
            with open(os.path.join(d, name), 'w') as f:
                f.write(init)
        for name in attr_files:
            with open(os.path.join(pe, name), 'w') as f:
                f.write('0\n')
        with open(os.path.join(pe, 'stats'), 'w') as f:
            f.write('submit_ok=0 submit_busy=0 submit_inval=0 no_addr=0\n'
                    'ring_dropped=0 ring_hwm_max=0 cpus_armed=0\n')
    return pdir


class TestPerfEventProducers(unittest.TestCase):
    def test_perf_event_attr_roundtrip_and_bools(self):
        pe = _damon_report.DamonPerfEventAttr(
                type=12, config='0x800009018', sample_period=1000,
                single_instance=True,
                exclude_kernel=0, exclude_user=1, exclude_hv=0)
        self.assertEqual(pe.type, 12)
        self.assertEqual(pe.config, 0x800009018)
        self.assertEqual(pe.sample_period, 1000)
        self.assertEqual(pe.single_instance, 1)
        self.assertEqual(pe.exclude_user, 1)
        self.assertNotIn('hot_record', _damon_report.perf_event_attr_names)
        self.assertFalse(hasattr(pe, 'hot_record'))

        kv = pe.to_kvpairs(raw=True)
        self.assertIs(kv['single_instance'], True)
        self.assertNotIn('hot_record', kv)
        self.assertEqual(kv['config'], 0x800009018)
        pe2 = _damon_report.DamonPerfEventAttr.from_kvpairs(kv)
        self.assertEqual(pe2, pe)
        self.assertIn('single_instance=true', pe.to_str(False))

    def test_producer_hw_sample_and_user_report_roundtrip(self):
        pe = _damon_report.DamonPerfEventAttr(
                type=11, config=0, freq=0, sample_period=262144,
                sample_phys_addr=1, single_instance=False)
        prod = _damon_report.Producer(
                state='on', report_type='hw_sample',
                producer_id=42, perf_event=pe)
        kv = prod.to_kvpairs(raw=True)
        self.assertEqual(kv['state'], 'on')
        self.assertEqual(kv['report_type'], 'hw_sample')
        self.assertEqual(kv['producer_id'], 42)
        self.assertEqual(kv['perf_event']['sample_period'], 262144)
        self.assertIs(kv['perf_event']['single_instance'], False)
        prod2 = _damon_report.Producer.from_kvpairs(kv)
        self.assertEqual(prod2, prod)
        self.assertIn('hw_sample', prod.to_str(False))
        self.assertIn('id=42', prod.to_str(False))

        user_prod = _damon_report.Producer(
                state='on', report_type='user_report',
                addr_start=4096, addr_end=8192)
        ukv = user_prod.to_kvpairs(raw=True)
        self.assertEqual(ukv['report_type'], 'user_report')
        self.assertEqual(_damon_report.Producer.from_kvpairs(ukv), user_prod)

        with self.assertRaises(Exception):
            _damon_report.Producer(state='submit', report_type='hw_sample')

    def test_damon_prep_has_no_retired_perf_attrs(self):
        prep = _damon.DamonPrep(prep_action=_damon.prep_action_set_pgidle)
        self.assertFalse(hasattr(prep, 'sample_period'))
        self.assertFalse(hasattr(prep, 'single_instance'))

    def test_damon_filter_report_made_and_producer_id(self):
        f1 = _damon.DamonFilter(
                filter_type=_damon.damon_filter_type_report_made,
                matching=True, allow=True,
                filter_report_type='hw_sample',
                filter_producer_id=77)
        kv = f1.to_kvpairs(raw=True)
        self.assertEqual(kv['filter_report_type'], 'hw_sample')
        self.assertEqual(kv['filter_producer_id'], 77)
        f2 = _damon.DamonFilter.from_kvpairs(kv)
        self.assertEqual(f2, f1)
        self.assertIn('producer_id 77', f1.to_str(False))

        f_any = _damon.DamonFilter(
                filter_type=_damon.damon_filter_type_report_made,
                matching=True, allow=True,
                filter_report_type='hw_sample')
        self.assertNotIn('filter_producer_id', f_any.to_kvpairs(raw=True))
        self.assertNotEqual(f1, f_any)

        parsed, err = _damon_args.probe_filter_for(
                ['allow', 'report_made', 'hw_sample', '77'])
        self.assertIsNone(err)
        self.assertEqual(parsed, f1)

        parsed_anon, err = _damon_args.probe_filter_for(['allow', 'anon'])
        self.assertIsNone(err)
        self.assertIsNone(parsed_anon.filter_report_type)
        self.assertIsNone(parsed_anon.filter_producer_id)

    def test_sysfs_arm_read_rewrite_and_stop_producers(self):
        p0 = _damon_report.Producer(
                state='on', report_type='hw_sample',
                perf_event=_damon_report.DamonPerfEventAttr(
                    type=12, config=0x800009018, freq=0, sample_period=1000,
                    sample_freq=5000, single_instance=True, exclude_user=1))
        p1 = _damon_report.Producer(
                state='on', report_type='hw_sample',
                perf_event=_damon_report.DamonPerfEventAttr(
                    type=4, config=0x20d1, freq=1, sample_period=999,
                    sample_freq=5003, precise_ip=2))

        orig_root = _damon_sysfs.sysfs_root
        orig_dryrun_logs = _damo_fs.debug_dryrun_logs
        orig_dryrun_reads = _damo_fs.debug_dryrun_read_outputs
        _damo_fs.debug_dryrun_logs = None
        _damo_fs.debug_dryrun_read_outputs = None
        try:
            with tempfile.TemporaryDirectory() as tmp:
                # Omit optional exclude_user file to verify absent-file skip
                pdir = _mk_fake_producers_tree(tmp, 2, [101, 102],
                                               include_optional=False)
                _damon_sysfs.sysfs_root = tmp

                ids, err = _damon_report.arm_producers([p0, p1])
                self.assertIsNone(err)
                self.assertEqual(ids, [101, 102])

                with open(os.path.join(pdir, '0', 'report_type')) as f:
                    self.assertEqual(f.read().strip(), 'hw_sample')
                with open(os.path.join(pdir, '0', 'producer_state')) as f:
                    self.assertEqual(f.read().strip(), 'on')
                with open(os.path.join(pdir, '0', 'perf_event',
                                       'config')) as f:
                    self.assertEqual(f.read().strip(), str(0x800009018))
                with open(os.path.join(pdir, '0', 'perf_event',
                                       'sample_period')) as f:
                    self.assertEqual(f.read().strip(), '1000')
                # freq=0 skips sample_freq write
                with open(os.path.join(pdir, '0', 'perf_event',
                                       'sample_freq')) as f:
                    self.assertEqual(f.read().strip(), '0')
                with open(os.path.join(pdir, '0', 'perf_event',
                                       'single_instance')) as f:
                    self.assertEqual(f.read().strip(), '1')
                self.assertFalse(os.path.exists(
                    os.path.join(pdir, '0', 'perf_event', 'hot_record')))

                # freq=1 skips sample_period write
                with open(os.path.join(pdir, '1', 'perf_event',
                                       'sample_freq')) as f:
                    self.assertEqual(f.read().strip(), '5003')
                with open(os.path.join(pdir, '1', 'perf_event',
                                       'sample_period')) as f:
                    self.assertEqual(f.read().strip(), '0')

                read_back = _damon_report.read_producers()
                self.assertEqual(len(read_back), 2)
                self.assertEqual(read_back[0].producer_id, 101)
                self.assertEqual(read_back[0].report_type, 'hw_sample')
                self.assertEqual(read_back[0].state, 'on')
                self.assertEqual(read_back[0].perf_event.sample_period, 1000)
                self.assertEqual(read_back[0].perf_event.single_instance, 1)
                self.assertEqual(read_back[1].producer_id, 102)
                self.assertEqual(read_back[1].perf_event.sample_freq, 5003)

                # Stop disarms directly without rewriting report_type while on
                err = _damon_report.stop_producers()
                self.assertIsNone(err)
                for idx in (0, 1):
                    with open(os.path.join(pdir, '%d' % idx,
                                           'producer_state')) as f:
                        self.assertEqual(f.read().strip(), 'off')
        finally:
            _damon_sysfs.sysfs_root = orig_root
            _damo_fs.debug_dryrun_logs = orig_dryrun_logs
            _damo_fs.debug_dryrun_read_outputs = orig_dryrun_reads

    def test_sysfs_arm_producers_disarms_before_rewrite_and_rolls_back(self):
        p0 = _damon_report.Producer(
                state='on', report_type='hw_sample',
                perf_event=_damon_report.DamonPerfEventAttr(
                    type=11, sample_period=100))
        p1 = _damon_report.Producer(
                state='on', report_type='hw_sample',
                perf_event=_damon_report.DamonPerfEventAttr(
                    type=11, sample_period=200))

        orig_root = _damon_sysfs.sysfs_root
        orig_write = _damo_fs.write_file
        orig_dryrun_logs = _damo_fs.debug_dryrun_logs
        orig_dryrun_reads = _damo_fs.debug_dryrun_read_outputs
        _damo_fs.debug_dryrun_logs = None
        _damo_fs.debug_dryrun_read_outputs = None
        try:
            with tempfile.TemporaryDirectory() as tmp:
                pdir = _mk_fake_producers_tree(tmp, 2, [201, 202])
                _damon_sysfs.sysfs_root = tmp

                # Pre-arm producer 0 to verify disarm-before-rewrite
                with open(os.path.join(pdir, '0', 'producer_state'), 'w') as f:
                    f.write('on\n')
                write_order = []
                fail_target = os.path.join(pdir, '1', 'producer_state')

                def _tracking_write(filepath, content):
                    write_order.append((os.path.relpath(filepath, pdir),
                                        content))
                    if filepath == fail_target and content == 'on':
                        return 'simulated arm failure'
                    return orig_write(filepath, content)

                _damo_fs.write_file = _tracking_write
                ids, err = _damon_report.arm_producers([p0, p1])
                self.assertIsNone(ids)
                self.assertIsNotNone(err)
                self.assertIn('simulated arm failure', err)
                # Producer 0 was disarmed before report_type was written
                self.assertEqual(write_order[0], ('0/producer_state', 'off'))
                self.assertEqual(write_order[1], ('0/report_type', 'hw_sample'))
                # Rollback disarmed producer 0 after producer 1 failed
                with open(os.path.join(pdir, '0', 'producer_state')) as f:
                    self.assertEqual(f.read().strip(), 'off')
                with open(os.path.join(pdir, '1', 'producer_state')) as f:
                    self.assertEqual(f.read().strip(), 'off')
        finally:
            _damo_fs.write_file = orig_write
            _damon_sysfs.sysfs_root = orig_root
            _damo_fs.debug_dryrun_logs = orig_dryrun_logs
            _damo_fs.debug_dryrun_read_outputs = orig_dryrun_reads

    def test_sysfs_probe_filter_producer_id_read_write(self):
        f_with_id = _damon.DamonFilter(
                filter_type='report_made', matching=True, allow=True,
                filter_report_type='hw_sample', filter_producer_id=55)
        f_default = _damon.DamonFilter(
                filter_type='report_made', matching=True, allow=True,
                filter_report_type='hw_sample')

        orig_dryrun_logs = _damo_fs.debug_dryrun_logs
        orig_dryrun_reads = _damo_fs.debug_dryrun_read_outputs
        _damo_fs.debug_dryrun_logs = None
        _damo_fs.debug_dryrun_read_outputs = None
        try:
            with tempfile.TemporaryDirectory() as tmp:
                for name in ('type', 'matching', 'allow',
                             'filter_report_type', 'filter_producer_id'):
                    with open(os.path.join(tmp, name), 'w') as fh:
                        fh.write('0\n')
                err = _damon_sysfs.write_probe_filter_dir(tmp, f_with_id)
                self.assertIsNone(err)
                with open(os.path.join(tmp, 'filter_producer_id')) as fh:
                    self.assertEqual(fh.read().strip(), '55')
                self.assertEqual(_damon_sysfs.read_probe_filter_dir(tmp),
                                 f_with_id)

                # Clearing back to None writes '0' and reads back as None
                err = _damon_sysfs.write_probe_filter_dir(tmp, f_default)
                self.assertIsNone(err)
                with open(os.path.join(tmp, 'filter_producer_id')) as fh:
                    self.assertEqual(fh.read().strip(), '0')
                self.assertEqual(_damon_sysfs.read_probe_filter_dir(tmp),
                                 f_default)

            # Older kernel without filter_producer_id file skips cleanly
            with tempfile.TemporaryDirectory() as tmp:
                for name in ('type', 'matching', 'allow',
                             'filter_report_type'):
                    with open(os.path.join(tmp, name), 'w') as fh:
                        fh.write('none\n')
                err = _damon_sysfs.write_probe_filter_dir(tmp, f_with_id)
                self.assertIsNone(err)
                self.assertEqual(_damon_sysfs.read_probe_filter_dir(tmp),
                                 f_default)
        finally:
            _damo_fs.debug_dryrun_logs = orig_dryrun_logs
            _damo_fs.debug_dryrun_read_outputs = orig_dryrun_reads

    def test_args_report_producers_from_json_and_yaml(self):
        prod = _damon_report.Producer(
                state='on', report_type='hw_sample',
                perf_event=_damon_report.DamonPerfEventAttr(
                    type=12, config=0x800009018, sample_period=1000,
                    single_instance=True))
        doc = {'kdamonds': [], 'report_producers': [prod.to_kvpairs(raw=True)]}
        orig_argv = sys.argv
        try:
            sys.argv = ['damo', 'start', 'cfg']
            with tempfile.TemporaryDirectory() as tmp:
                json_path = os.path.join(tmp, 'cfg.json')
                with open(json_path, 'w') as f:
                    json.dump(doc, f)
                args = argparse.Namespace(kdamonds=None,
                                          deducible_target=json_path)
                prods, err = _damon_args.report_producers_for(args)
                self.assertIsNone(err)
                self.assertEqual(prods, [prod])

                if _have_yaml:
                    yaml_path = os.path.join(tmp, 'cfg.yaml')
                    with open(yaml_path, 'w') as f:
                        yaml.safe_dump({
                            'kdamonds': [],
                            'report_producers': [dict(
                                state='on',
                                report_type='hw_sample',
                                perf_event=dict(
                                    type=12, config=0x800009018,
                                    sample_period=1000,
                                    single_instance=True))],
                        }, f)
                    args_y = argparse.Namespace(kdamonds=None,
                                                deducible_target=yaml_path)
                    prods_y, err_y = _damon_args.report_producers_for(args_y)
                    self.assertIsNone(err_y)
                    self.assertEqual(prods_y, [prod])
        finally:
            sys.argv = orig_argv


if __name__ == '__main__':
    unittest.main()

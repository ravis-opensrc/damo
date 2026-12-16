# SPDX-License-Identifier: GPL-2.0

"""
Contains core functions for DAMON report system control.
"""

import collections

import _damo_fmt_str
import _damon_sysfs

report_type_user_report = 'user_report'
report_type_hw_sample = 'hw_sample'
report_types = [
        report_type_user_report,
        report_type_hw_sample,
        ]

producer_state_on = "on"
producer_state_off = "off"
producer_state_submit = "submit"

producer_states = [
        producer_state_on,
        producer_state_off,
        producer_state_submit,
        ]

perf_event_attr_names = [
        'type', 'config', 'config1', 'config2',
        'sample_period', 'freq', 'sample_freq',
        'sample_phys_addr',
        'precise_ip', 'wakeup_events',
        'exclude_kernel', 'exclude_user', 'exclude_hv',
        'single_instance',
        ]

_perf_event_bool_attrs = set(['single_instance'])

def _parse_perf_attr_val(val):
    if val is None:
        return None
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, int):
        return val
    s = str(val).strip().lower()
    if s in ('true', 'y', 'yes'):
        return 1
    if s in ('false', 'n', 'no'):
        return 0
    return int(s, 0)

class DamonPerfEventAttr:
    type = None
    config = None
    config1 = None
    config2 = None
    sample_period = None
    freq = None
    sample_freq = None
    sample_phys_addr = None
    precise_ip = None
    wakeup_events = None
    exclude_kernel = None
    exclude_user = None
    exclude_hv = None
    single_instance = None

    def __init__(self, type=None, config=None, config1=None, config2=None,
                 sample_period=None, freq=None, sample_freq=None,
                 sample_phys_addr=None,
                 precise_ip=None, wakeup_events=None,
                 exclude_kernel=None, exclude_user=None, exclude_hv=None,
                 single_instance=None):
        vals = {
                'type': type,
                'config': config,
                'config1': config1,
                'config2': config2,
                'sample_period': sample_period,
                'freq': freq,
                'sample_freq': sample_freq,
                'sample_phys_addr': sample_phys_addr,
                'precise_ip': precise_ip,
                'wakeup_events': wakeup_events,
                'exclude_kernel': exclude_kernel,
                'exclude_user': exclude_user,
                'exclude_hv': exclude_hv,
                'single_instance': single_instance,
                }
        for attr in perf_event_attr_names:
            setattr(self, attr, _parse_perf_attr_val(vals[attr]))

    def to_str(self, raw=False):
        parts = []
        for attr in perf_event_attr_names:
            val = getattr(self, attr)
            if val is not None:
                if attr in _perf_event_bool_attrs and not raw:
                    parts.append('%s=%s' % (attr, 'true' if val else 'false'))
                else:
                    parts.append('%s=%d' % (attr, val))
        return ' '.join(parts)

    def __str__(self):
        return self.to_str(False)

    def __eq__(self, other):
        if type(self) != type(other):
            return False
        return all(getattr(self, attr) == getattr(other, attr)
                   for attr in perf_event_attr_names)

    def to_kvpairs(self, raw=False):
        kv = collections.OrderedDict()
        for attr in perf_event_attr_names:
            val = getattr(self, attr)
            if val is not None:
                if attr in _perf_event_bool_attrs:
                    kv[attr] = bool(val)
                else:
                    kv[attr] = val
        return kv

    @classmethod
    def from_kvpairs(cls, kv):
        if kv is None:
            return None
        kwargs = {}
        for attr in perf_event_attr_names:
            if attr in kv and kv[attr] is not None:
                kwargs[attr] = kv[attr]
        return cls(**kwargs)

class Producer:
    state = None
    report_type = None
    addr_start = None
    addr_end = None
    producer_id = None
    perf_event = None

    def __init__(self, state=producer_state_on,
                 report_type=report_type_user_report,
                 addr_start=None, addr_end=None,
                 producer_id=None, perf_event=None):
        if not state in producer_states:
            raise Exception('unknown report producer state (%s)' % state)
        if state == producer_state_submit and \
                report_type != report_type_user_report:
            raise Exception('producer state %s for type %s is unsupported' %
                            (state, report_type))
        if not report_type in report_types:
            raise Exception('unknown report type (%s)' % report_type)
        if report_type == report_type_user_report and (
                addr_start is None or addr_end is None):
            raise Exception('invalid address range (%s, %s) for %s report type'
                            % (addr_start, addr_end, report_type))

        self.state = state
        self.report_type = report_type
        if addr_start is not None:
            self.addr_start = _damo_fmt_str.text_to_bytes(addr_start)
        if addr_end is not None:
            self.addr_end = _damo_fmt_str.text_to_bytes(addr_end)
        if producer_id is not None:
            self.producer_id = int(producer_id)
        if report_type == report_type_hw_sample and perf_event is not None:
            if isinstance(perf_event, dict):
                perf_event = DamonPerfEventAttr.from_kvpairs(perf_event)
            elif not isinstance(perf_event, DamonPerfEventAttr):
                raise Exception('invalid perf_event (%s)' % perf_event)
            self.perf_event = perf_event

    def to_str(self, raw=False):
        words = ['%s' % self.report_type]
        if self.producer_id is not None:
            words.append('id=%d' % self.producer_id)
        if self.report_type == report_type_user_report:
            words.append('address [%s, %s)' % (
                _damo_fmt_str.format_sz(self.addr_start, raw),
                _damo_fmt_str.format_sz(self.addr_end, raw)))
        elif self.report_type == report_type_hw_sample and \
                self.perf_event is not None:
            pe_str = self.perf_event.to_str(raw)
            if pe_str:
                words.append('perf_event (%s)' % pe_str)
        if self.state == producer_state_on:
            words.append('enabled')
        elif self.state == producer_state_off:
            words.append('disabled')
        return ' '.join(words)

    def __str__(self):
        return self.to_str(False)

    def __eq__(self, other):
        return type(self) == type(other) and \
                self.state == other.state and \
                self.report_type == other.report_type and \
                self.addr_start == other.addr_start and \
                self.addr_end == other.addr_end and \
                self.producer_id == other.producer_id and \
                self.perf_event == other.perf_event

    def to_kvpairs(self, raw=False):
        kv = collections.OrderedDict()
        kv['state'] = self.state
        kv['report_type'] = self.report_type
        if self.producer_id is not None:
            kv['producer_id'] = self.producer_id
        if self.addr_start is not None:
            kv['addr_start'] = _damo_fmt_str.format_sz(self.addr_start, raw)
            kv['addr_end'] = _damo_fmt_str.format_sz(self.addr_end, raw)
        if self.perf_event is not None:
            kv['perf_event'] = self.perf_event.to_kvpairs(raw)
        return kv

    @classmethod
    def from_kvpairs(cls, kv):
        report_type = kv.get('report_type')
        if report_type is None:
            if 'perf_event' in kv:
                report_type = report_type_hw_sample
            else:
                report_type = report_type_user_report
        state = kv.get('state', producer_state_on)
        perf_event = kv.get('perf_event')
        if perf_event is not None and isinstance(perf_event, dict):
            perf_event = DamonPerfEventAttr.from_kvpairs(perf_event)
        return cls(
                state=state,
                report_type=report_type,
                addr_start=kv.get('addr_start'),
                addr_end=kv.get('addr_end'),
                producer_id=kv.get('producer_id'),
                perf_event=perf_event)

def read_producers():
    return _damon_sysfs.current_report_producers()

def stop_producers():
    return _damon_sysfs.stop_report_producers()

def update_producers(producers):
    return _damon_sysfs.update_report_producers(producers)

def arm_producers(producers):
    return _damon_sysfs.arm_report_producers(producers)

def submit_report(producer_idx):
    return _damon_sysfs.submit_report(producer_idx)

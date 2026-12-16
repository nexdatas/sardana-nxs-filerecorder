#!/usr/bin/env python
#   This file is part of nexdatas - Tango Server for NeXus data writer
#
#    Copyright (C) 2026 DESY, Jan Kotanski <jkotan@mail.desy.de>
#
#    nexdatas is free software: you can redistribute it and/or modify
#    it under the terms of the GNU General Public License as published by
#    the Free Software Foundation, either version 3 of the License, or
#    (at your option) any later version.
#
#    nexdatas is distributed in the hope that it will be useful,
#    but WITHOUT ANY WARRANTY; without even the implied warranty of
#    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#    GNU General Public License for more details.
#
#    You should have received a copy of the GNU General Public License
#    along with nexdatas.  If not, see <http://www.gnu.org/licenses/>.
#
# \file h5mapbuilder_test.py
# unittests for the NXS h5map builder
#
import datetime
import json
import os
import shutil
import tempfile
import unittest

try:
    from sardananxsrecorder import nxsrecorder
    from sardananxsrecorder.h5mapbuilder import (
        NXSH5MapBuilder, StreamResolver)
    RECORDER = True
except Exception:
    RECORDER = False

try:
    from blissdata.h5map import HDF5Item
except Exception:
    HDF5Item = None

try:
    from nxstools import h5mapwriter  # noqa: F401
    from nxswriter import TangoDataWriter
    H5MAP = "h5map" in TangoDataWriter.WRITERS
except Exception:
    H5MAP = False


XML = """<definition>
 <group type="NXentry" name="scan_00012">
  <group type="NXinstrument" name="instrument">
   <group type="NXdetector" name="det">
    <field units="m" type="NX_FLOAT32" name="counter">
     <strategy mode="STEP"/>
     <datasource type="CLIENT" name="exp_c01"><record name="exp_c01"/>
     </datasource>
    </field>
   </group>
  </group>
  <field type="NX_CHAR" name="start_time">
   <strategy mode="INIT"/>
   <datasource type="CLIENT" name="start_time">
    <record name="start_time"/></datasource>
  </field>
  <field type="NX_CHAR" name="end_time">
   <strategy mode="FINAL"/>
   <datasource type="CLIENT" name="end_time">
    <record name="end_time"/></datasource>
  </field>
  <field type="NX_CHAR" name="end_reason">
   <strategy mode="FINAL"/>
   <datasource type="CLIENT" name="end_reason">
    <record name="end_reason"/></datasource>
  </field>
 </group>
</definition>"""

DATADESC = {
    "exp_c01": {"label": "exp_c01",
                "name": "tango://haso:10000/expchan/ctctrl01/1"},
    "mot01": {"label": "mot01", "name": "motor/motctrl01/1"},
}


class FakeMacro(object):

    def __init__(self, env):
        self.env = env
        self.messages = []
        self._gScan = None

    def getAllEnv(self):
        return dict(self.env)

    def getEnv(self, name, default=None):
        if name in self.env:
            return self.env[name]
        if default is not None:
            return default
        raise Exception("Unknown env %s" % name)

    def warning(self, *args):
        self.messages.append(("warning", args))

    def info(self, *args):
        self.messages.append(("info", args))

    def debug(self, *args):
        pass

    def error(self, *args):
        self.messages.append(("error", args))


class FakeRecordList(object):

    def __init__(self, env):
        self.env = env

    def getEnviron(self):
        return self.env

    def getEnvironValue(self, name):
        return self.env[name]


class FakeSelector(object):
    """ in-process NXSRecSelector stand-in
    """
    version = "3.0.0"
    mntgrp = "mg1"
    mntGrp = "mg1"
    profileConfiguration = json.dumps({"AppendEntry": True,
                                       "MntGrpConfiguration": "{}"})
    cachecomponent = ""

    def __init__(self):
        self.commands = []

    def importEnvProfile(self):
        self.commands.append("importEnvProfile")

    def availableProfiles(self):
        return ["mg1"]

    def fetchProfile(self):
        self.commands.append("fetchProfile")

    def mntGrpConfiguration(self):
        return "{}"

    def removeDynamicComponent(self, name):
        self.commands.append("removeDynamicComponent")


class FakeGScan(object):

    def __init__(self, recordlist, recorders):
        self.data = recordlist

        class Handler(object):
            pass

        self._data_handler = Handler()
        self._data_handler.recorders = recorders


@unittest.skipUnless(RECORDER, "sardananxsrecorder is not available")
class StreamResolverTest(unittest.TestCase):

    def test_resolver(self):
        res = StreamResolver(DATADESC)
        self.assertEqual(res("/p", "exp_c01", "", "STEP"), "exp_c01")
        self.assertEqual(res("/p", "", "EXP_C01", "STEP"), "exp_c01")
        self.assertEqual(
            res("/p", "c1", "tango://haso:10000/expchan/ctctrl01/1",
                "STEP"), "exp_c01")
        self.assertEqual(
            res("/p", "c1", "haso:10000/expchan/ctctrl01/1", "STEP"),
            "exp_c01")
        self.assertEqual(
            res("/p", "c1", "expchan/ctctrl01/1", "STEP"), "exp_c01")
        self.assertEqual(
            res("/p", "", "motor/motctrl01/1", "STEP"), "mot01")
        self.assertEqual(res("/p", "other", "other", "STEP"), None)
        self.assertEqual(StreamResolver(None)("/p", "a", "b", "STEP"), None)


@unittest.skipUnless(RECORDER and H5MAP,
                     "sardananxsrecorder or the h5map writer not available")
class NXSH5MapBuilderTest(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.selector = FakeSelector()
        self._settings = nxsrecorder.__dict__.get("Settings")
        import nxsrecconfig.Settings as settings
        self._orig_settings = settings.Settings
        settings.Settings = lambda: self.selector
        self._orig_create = getattr(
            nxsrecorder.NXS_FileRecorder,
            "_NXS_FileRecorder__createConfiguration")
        nxsrecorder.NXS_FileRecorder.\
            _NXS_FileRecorder__createConfiguration = \
            lambda rec, userdata: XML
        self.env = {
            "ScanDir": self.tmpdir,
            "ScanFile": ["test.nxs", "test.dat"],
            "ScanID": 12,
            "NeXusSelectorDevice": "module",
            "ActiveMntGrp": "mg1",
            "NeXusConfiguration": {},
        }
        start = datetime.datetime(2026, 11, 25, 10, 0, 0)
        self.recordlist = FakeRecordList({
            "serialno": 12, "title": "ascan mot01 0 1 2 0.1",
            "starttime": start,
            "endtime": start + datetime.timedelta(seconds=5),
            "endstatus": None,
        })
        self.macro = FakeMacro(self.env)

    def tearDown(self):
        import nxsrecconfig.Settings as settings
        settings.Settings = self._orig_settings
        nxsrecorder.NXS_FileRecorder.\
            _NXS_FileRecorder__createConfiguration = self._orig_create
        shutil.rmtree(self.tmpdir)

    def recorder(self):
        return nxsrecorder.NXS_FileRecorder(
            os.path.join(self.tmpdir, "test.nxs"), macro=self.macro)

    def scan_info(self, filename=None, save=True):
        if filename is None:
            filename = os.path.join(self.tmpdir, "test.nxs")
        return {"datadesc": DATADESC, "save": save, "filename": filename}

    def entry(self, h5maps):
        json.dumps(h5maps, allow_nan=False)
        if HDF5Item is not None:
            for h5map in h5maps.values():
                HDF5Item.validate_python(h5map)
        # AppendEntry: one file, the entry name with the scan number
        fname = os.path.join(self.tmpdir, "test.nxs")
        self.assertEqual(list(h5maps.keys()), [fname])
        # nexus_logs: the configuration log of NXSDataWriter
        self.assertEqual(
            sorted(h5maps[fname]["children"].keys()),
            ["nexus_logs", "scan_00012"])
        return h5maps[fname]["children"]["scan_00012"]["children"]

    def test_entry_with_scan_number_without_append_entry(self):
        # the blissdata writer can save several scans in one file,
        # e.g. with nx_single_file, so the entry has the scan number
        # also when the recorder writes one file per scan
        selector = FakeSelector.profileConfiguration
        FakeSelector.profileConfiguration = json.dumps(
            {"AppendEntry": False, "MntGrpConfiguration": "{}"})
        # the configuration server replaces $var.serialno, e.g. in the
        # entry name scan$var.serialno of NXSRecSelector components
        nxsrecorder.NXS_FileRecorder.\
            _NXS_FileRecorder__createConfiguration = \
            lambda rec, userdata: XML.replace(
                'name="scan_00012"', 'name="scan%s"'
                % rec._NXS_FileRecorder__vars["vars"]["serialno"])
        try:
            rec = self.recorder()
            self.macro._gScan = FakeGScan(self.recordlist, [rec])
            fname = os.path.join(self.tmpdir, "scans.nxs")
            start = NXSH5MapBuilder(self.macro).start(
                self.scan_info(filename=fname), [])
            self.assertEqual(sorted(start[fname]["children"].keys()),
                             ["nexus_logs", "scan_00012"])
        finally:
            FakeSelector.profileConfiguration = selector

    def test_scan_recorders(self):
        rec = self.recorder()
        self.macro._gScan = FakeGScan(self.recordlist, [object(), rec])
        builder = NXSH5MapBuilder(self.macro)

        start = builder.start(self.scan_info(), [])
        self.assertTrue(rec.h5map_mode)
        self.assertEqual(builder.owned, [])
        entry = self.entry(start)
        self.assertEqual(
            sorted(entry.keys()), ["instrument", "start_time"])
        self.assertEqual(entry["start_time"]["value"],
                         "2026-11-25T10:00:00.000000+0100")
        counter = entry["instrument"]["children"]["det"]["children"][
            "counter"]
        self.assertEqual(counter["value"],
                         {"type": "stream", "stream": "exp_c01"})

        # the scan data handler: second start, records and the end
        rec.startRecordList(self.recordlist)

        class Record(object):
            data = {"exp_c01": 1.5}
        rec.writeRecord(Record())
        rec.endRecordList(self.recordlist)

        end = builder.end(self.scan_info())
        entry = self.entry(end)
        self.assertEqual(
            sorted(entry.keys()),
            ["end_reason", "end_time", "instrument", "start_time"])
        self.assertEqual(entry["end_time"]["value"],
                         "2026-11-25T10:00:05.000000+0100")
        self.assertEqual(
            entry["instrument"]["children"]["det"]["children"][
                "counter"]["value"],
            {"type": "stream", "stream": "exp_c01"})
        self.assertFalse(os.path.exists(
            os.path.join(self.tmpdir, "test.nxs")))

    def test_owned_recorders(self):
        self.macro._gScan = FakeGScan(self.recordlist, [])
        builder = NXSH5MapBuilder(self.macro)
        start = builder.start(self.scan_info(), [])
        self.assertEqual(len(builder.owned), 1)
        self.assertEqual(sorted(self.entry(start).keys()),
                         ["instrument", "start_time"])
        end = builder.end(self.scan_info())
        self.assertEqual(builder.owned, [])
        self.assertTrue("end_time" in self.entry(end))

    def test_recorder_of_recorder_path(self):
        # sardana loads the recorders of RecorderPath as separate modules
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "nxsrecorder_of_recorder_path", nxsrecorder.__file__)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        orig = module.NXS_FileRecorder._NXS_FileRecorder__createConfiguration
        module.NXS_FileRecorder._NXS_FileRecorder__createConfiguration = \
            lambda rec, userdata: XML
        try:
            rec = module.NXS_FileRecorder(
                os.path.join(self.tmpdir, "test.nxs"), macro=self.macro)
            self.assertFalse(
                isinstance(rec, nxsrecorder.NXS_FileRecorder))
            self.macro._gScan = FakeGScan(self.recordlist, [rec])
            builder = NXSH5MapBuilder(self.macro)
            start = builder.start(self.scan_info(), [])
            self.assertEqual(builder.recorders, [rec])
            self.assertEqual(builder.owned, [])
            self.assertTrue(rec.h5map_mode)
            self.assertEqual(sorted(self.entry(start).keys()),
                             ["instrument", "start_time"])
        finally:
            module.NXS_FileRecorder.\
                _NXS_FileRecorder__createConfiguration = orig

    def test_owned_recorders_with_macro_proxy(self):
        # the blissdata publisher of sardana passes a weak macro proxy
        import weakref
        self.macro._gScan = FakeGScan(self.recordlist, [])
        builder = NXSH5MapBuilder(weakref.proxy(self.macro))
        start = builder.start(self.scan_info(), [])
        self.assertEqual(len(builder.owned), 1)
        self.assertEqual(sorted(self.entry(start).keys()),
                         ["instrument", "start_time"])
        end = builder.end(self.scan_info())
        self.assertTrue("end_time" in self.entry(end))

    def test_rollback(self):
        rec = self.recorder()
        self.macro._gScan = FakeGScan(self.recordlist, [rec])
        builder = NXSH5MapBuilder(self.macro)

        def fail(*args):
            raise Exception("export failed")
        builder._h5maps = fail
        with self.assertRaises(Exception):
            builder.start(self.scan_info(), [])
        self.assertFalse(rec.h5map_mode)
        self.assertEqual(rec.h5maps(), {})
        self.assertEqual(builder.recorders, [])

    def test_not_saved_scan(self):
        # e.g. step scans with the classic recorders and without
        # nx_scan_file: the NXS recorder writes the file itself
        for scan_info in [self.scan_info(save=False),
                          self.scan_info(filename=""),
                          {"datadesc": DATADESC}]:
            rec = self.recorder()
            self.macro._gScan = FakeGScan(self.recordlist, [rec])
            builder = NXSH5MapBuilder(self.macro)
            self.assertEqual(builder.start(scan_info, []), {})
            self.assertFalse(rec.h5map_mode)
            self.assertEqual(builder.recorders, [])
            self.assertEqual(builder.end(scan_info), {})

    def test_h5map_of_scan_file(self):
        # e.g. nx_scan_file: the h5map is the one of the saved file
        rec = self.recorder()
        self.macro._gScan = FakeGScan(self.recordlist, [rec])
        fname = os.path.join(self.tmpdir, "scans.h5")
        start = NXSH5MapBuilder(self.macro).start(
            self.scan_info(filename=fname), [])
        self.assertEqual(list(start.keys()), [fname])
        self.assertEqual(sorted(start[fname]["children"].keys()),
                         ["nexus_logs", "scan_00012"])

    def test_recorder_uses_the_saved_file(self):
        # e.g. the SciCat dataset list and the measurement file name the
        # file saved by the blissdata writer
        rec = self.recorder()
        recorder_file = rec.filename
        self.macro._gScan = FakeGScan(self.recordlist, [rec])
        fname = os.path.join(self.tmpdir, "scans", "scans_0012.h5")
        builder = NXSH5MapBuilder(self.macro)
        builder.start(self.scan_info(filename=fname), [])
        self.assertEqual(rec.filename, fname)
        self.assertEqual(rec.getFileName(), fname)

        # the scan data handler starts the recorder again
        rec.startRecordList(self.recordlist)
        self.assertEqual(rec.filename, fname)
        rec.endRecordList(self.recordlist)
        self.assertEqual(list(builder.end(self.scan_info(fname)).keys()),
                         [fname])
        self.assertEqual(rec.filename, fname)

        rec.disable_h5map()
        self.assertEqual(rec.filename, recorder_file)

    def test_first_recorder_only(self):
        rec1 = self.recorder()
        rec2 = nxsrecorder.NXS_FileRecorder(
            os.path.join(self.tmpdir, "other.nxs"), macro=self.macro)
        self.macro._gScan = FakeGScan(self.recordlist, [rec1, rec2])
        builder = NXSH5MapBuilder(self.macro)
        start = builder.start(self.scan_info(), [])
        self.assertEqual(builder.recorders, [rec1])
        self.assertTrue(rec1.h5map_mode)
        # the other recorder writes its file itself
        self.assertFalse(rec2.h5map_mode)
        self.entry(start)

    def test_no_nexus_file(self):
        self.env["ScanFile"] = ["test.dat"]
        self.macro._gScan = FakeGScan(self.recordlist, [])
        with self.assertRaises(Exception):
            NXSH5MapBuilder(self.macro).start(self.scan_info(), [])


@unittest.skipUnless(RECORDER, "sardananxsrecorder is not available")
class SardanaVersionTest(unittest.TestCase):

    def test_sardana_version(self):
        version = nxsrecorder._sardana_version
        self.assertEqual(version("3.8.1-alpha"), 308)
        self.assertEqual(version("3.8.0"), 308)
        self.assertEqual(version("3.4"), 304)
        self.assertEqual(version("3.10.2rc1"), 310)
        self.assertEqual(version("4"), 400)
        self.assertEqual(version("3.0a1"), 300)

    def test_macro_ref(self):
        import weakref
        macro = FakeMacro({})
        self.assertIs(nxsrecorder._macro_ref(macro)(), macro)
        proxy = weakref.proxy(macro)
        self.assertIs(nxsrecorder._macro_ref(proxy)(), proxy)
        self.assertEqual(nxsrecorder._macro_ref(None), None)


@unittest.skipUnless(RECORDER, "sardananxsrecorder cannot be imported")
class RecorderPathTest(unittest.TestCase):
    """ loading the modules as MacroServer does for RecorderPath, i.e. as
    top-level modules by their file location without changing sys.path
    """

    MODULES = ("nxsrecorder", "h5mapbuilder")

    def setUp(self):
        import sys
        self.dir = tempfile.mkdtemp()
        package = os.path.dirname(os.path.abspath(nxsrecorder.__file__))
        for name in self.MODULES:
            shutil.copy(os.path.join(package, name + ".py"), self.dir)
        self.modules = {name: sys.modules.pop(name, None)
                        for name in self.MODULES}
        self.path = list(sys.path)

    def tearDown(self):
        import sys
        for name, module in self.modules.items():
            sys.modules.pop(name, None)
            if module is not None:
                sys.modules[name] = module
        shutil.rmtree(self.dir)

    def load(self, name, register=False):
        """ loads a module of the RecorderPath directory by its file location

        :param name: module name
        :type name: :obj:`str`
        :param register: add the module to sys.modules as MacroServer does
                         after checking it
        :type register: :obj:`bool`
        :returns: module
        :rtype: :obj:`module`
        """
        import importlib.util
        import sys
        spec = importlib.util.spec_from_file_location(
            name, os.path.join(self.dir, name + ".py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        if register:
            sys.modules[name] = module
        return module

    def recorder_file(self, builder):
        """ provides the file of the nxsrecorder module used by a builder

        :param builder: h5mapbuilder module
        :type builder: :obj:`module`
        :returns: file name
        :rtype: :obj:`str`
        """
        return os.path.abspath(builder._recorder_module().__file__)

    def test_builder_before_recorder(self):
        import sys
        self.assertNotIn(self.dir, sys.path)
        builder = self.load("h5mapbuilder")
        self.assertTrue(hasattr(builder, "NXSH5MapBuilder"))
        self.assertEqual(builder.NXS_FileRecorder.__name__,
                         "NXS_FileRecorder")
        self.assertEqual(self.recorder_file(builder),
                         os.path.join(self.dir, "nxsrecorder.py"))
        self.assertEqual(sys.path, self.path)

    def test_recorder_before_builder(self):
        recorder = self.load("nxsrecorder", register=True)
        builder = self.load("h5mapbuilder", register=True)
        # the recorder class of MacroServer is used by the builder
        self.assertIs(builder.NXS_FileRecorder, recorder.NXS_FileRecorder)

    def test_other_registered_recorder(self):
        import sys
        # nxsrecorder of another directory, e.g. of the package
        sys.modules["nxsrecorder"] = nxsrecorder
        builder = self.load("h5mapbuilder")
        self.assertIsNot(builder.NXS_FileRecorder,
                         nxsrecorder.NXS_FileRecorder)
        self.assertEqual(self.recorder_file(builder),
                         os.path.join(self.dir, "nxsrecorder.py"))

    def test_package_import(self):
        from sardananxsrecorder import h5mapbuilder
        self.assertIs(h5mapbuilder.NXS_FileRecorder,
                      nxsrecorder.NXS_FileRecorder)


if __name__ == '__main__':
    unittest.main()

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

""" h5map builder of NeXus files configured by NXSRecSelector

The builder lets blissdata (e.g. blisswriter) write the NeXus files of
:class:`sardananxsrecorder.nxsrecorder.NXS_FileRecorder` with the
structure configured by the selected NXSConfigServer components.

It is registered in the ``sardana.h5maps`` entry point group as ``nxs``
and selected with::

    senv BlissdataH5Map nxs

The NXS recorders of the scan are switched to the h5map mode, so their
NXSDataWriter builds the NeXus tree in memory and the recorders do not
write the files themselves.  INIT data are exported when the scan starts,
STEP fields are exported as blissdata streams of the scan channels and
FINAL data are exported when the scan ends.
"""

import importlib.util
import os
import sys

try:
    from sardana.data.publishers.blissdata.h5map import H5MapBuilder
except Exception:
    class H5MapBuilder(object):
        """ h5map builder base of sardana without the blissdata publisher
        """

        def __init__(self, macro):
            """ constructor

            :param macro: the scan macro
            :type macro: :class:`sardana.macroserver.macro.Macro`
            """
            self.macro = macro


def _recorder_module():
    """ provides the nxsrecorder module of the directory of this module

    MacroServer loads every module of RecorderPath as a top-level module,
    i.e. without the parent package, and does not add RecorderPath to
    sys.path.  The nxsrecorder module loaded by MacroServer from the same
    directory is used if it is registered, otherwise the file is loaded.

    :returns: nxsrecorder module
    :rtype: :obj:`module`
    """
    path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "nxsrecorder.py")
    module = sys.modules.get("nxsrecorder")
    if module is None or \
            os.path.abspath(getattr(module, "__file__", "") or "") != path:
        spec = importlib.util.spec_from_file_location("nxsrecorder", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


if __package__:
    # imported as sardananxsrecorder.h5mapbuilder
    from .nxsrecorder import NXS_FileRecorder
else:
    # loaded by MacroServer from RecorderPath as a top-level module
    NXS_FileRecorder = _recorder_module().NXS_FileRecorder


def _keys(name):
    """ provides lookup keys of a channel name

    :param name: channel name, alias or label
    :type name: :obj:`str`
    :returns: lookup keys
    :rtype: :obj:`list` <:obj:`str`>
    """
    if not name:
        return []
    name = str(name).lower()
    keys = [name]
    if name.startswith("tango://"):
        name = name[len("tango://"):]
        keys.append(name)
    if "/" in name and ":" in name.split("/")[0]:
        # without the tango host
        keys.append(name.split("/", 1)[1])
    return keys


def _is_nxs_recorder(recorder):
    """ checks if the recorder is a NeXus file recorder

    Sardana loads the recorders of ``RecorderPath`` as separate modules,
    i.e. their classes differ from :class:`NXS_FileRecorder` imported here.

    :param recorder: scan recorder
    :type recorder: :class:`sardana.macroserver.scan.recorder.DataRecorder`
    :returns: True for the NeXus file recorder
    :rtype: :obj:`bool`
    """
    return isinstance(recorder, NXS_FileRecorder) or \
        type(recorder).__name__ == NXS_FileRecorder.__name__


class StreamResolver(object):
    """ resolves stream names of STEP datasources

    Sardana publishes the channel data in blissdata streams named by the
    channel labels.  The datasource names and records of the NeXus
    configuration usually are channel aliases or channel full names.
    """

    def __init__(self, datadesc):
        """ constructor

        :param datadesc: ``datadesc`` of the scan info, i.e.
                         ``{label: {"name": ..., "label": ...}}``
        :type datadesc: :obj:`dict` <:obj:`str`, :obj:`dict`>
        """
        #: (:obj:`dict` <:obj:`str`, :obj:`str`>) stream names by keys
        self.streams = {}
        for label, desc in (datadesc or {}).items():
            desc = desc if isinstance(desc, dict) else {}
            stream = desc.get("label", label)
            for name in [label, desc.get("label"), desc.get("name")]:
                for key in _keys(name):
                    self.streams.setdefault(key, stream)

    def __call__(self, path, dsname, record, strategy):
        """ provides the stream name of a STEP field

        :param path: field path
        :type path: :obj:`str`
        :param dsname: datasource name
        :type dsname: :obj:`str`
        :param record: datasource record
        :type record: :obj:`str`
        :param strategy: field strategy
        :type strategy: :obj:`str`
        :returns: stream name or None
        :rtype: :obj:`str`
        """
        for name in [record, dsname]:
            for key in _keys(name):
                if key in self.streams:
                    return self.streams[key]
        return None


class NXSH5MapBuilder(H5MapBuilder):
    """ builds h5maps of NeXus files configured by NXSRecSelector

    The h5map of the first NXS recorder of the scan is exported for the
    file saved by the blissdata writer, i.e. ``filename`` of the scan info.
    Without saving by the blissdata writer, e.g. in step scans with the
    classic recorders and without ``nx_scan_file``, the NXS recorders write
    their files themselves.
    """

    def __init__(self, macro):
        """ constructor

        :param macro: the scan macro
        :type macro: :class:`sardana.macroserver.macro.Macro`
        """
        H5MapBuilder.__init__(self, macro)
        #: (:obj:`list` <:class:`NXS_FileRecorder`>) recorders of the scan
        self.recorders = []
        #: (:obj:`list` <:class:`NXS_FileRecorder`>) recorders
        #:   which are not driven by the scan data handler
        self.owned = []
        #: (:class:`StreamResolver`) stream name resolver
        self.streams = None
        #: (:class:`sardana.macroserver.scan.scandata.ScanData`) record list
        self.recordlist = None
        #: (:obj:`str`) file saved by the blissdata writer
        self.filename = None

    def _gscan(self):
        """ provides the scan of the macro

        :returns: the scan
        :rtype: :class:`sardana.macroserver.scan.gscan.GScan`
        """
        gscan = getattr(self.macro, "_gScan", None)
        if gscan is None:
            raise Exception("NXSH5MapBuilder: the macro has no scan")
        return gscan

    def _scan_recorders(self, gscan):
        """ provides the NXS recorders added to the scan data handler

        :param gscan: the scan
        :type gscan: :class:`sardana.macroserver.scan.gscan.GScan`
        :returns: NXS recorders
        :rtype: :obj:`list` <:class:`NXS_FileRecorder`>
        """
        handler = getattr(gscan, "_data_handler", None)
        recorders = getattr(handler, "recorders", None) or []
        return [rec for rec in recorders
                if _is_nxs_recorder(rec)]

    def _new_recorders(self):
        """ creates NXS recorders for the NeXus files of ScanFile

        It is used when the scan does not run the classic file recorders.

        :returns: NXS recorders
        :rtype: :obj:`list` <:class:`NXS_FileRecorder`>
        """
        try:
            scan_dir = self.macro.getEnv("ScanDir")
            scan_files = self.macro.getEnv("ScanFile")
        except Exception:
            return []
        if isinstance(scan_files, str):
            scan_files = [scan_files]
        exts = set(NXS_FileRecorder.formats.values())
        for fname in scan_files or []:
            if os.path.splitext(fname)[1].lower() in exts:
                return [NXS_FileRecorder(
                    os.path.join(scan_dir, fname), macro=self.macro)]
        return []

    def _h5maps(self, skip=None):
        """ collects the h5maps of all recorders

        :param skip: strategies of fields to be skipped
        :type skip: :obj:`list` <:obj:`str`>
        :returns: ``{file name: h5map}``, i.e. the h5map of the file saved
            by the blissdata writer
        :rtype: :obj:`dict` <:obj:`str`, `any`>
        """
        h5maps = {}
        for rec in self.recorders:
            h5maps.update(rec.h5maps(self.streams, skip))
        if not h5maps:
            return {}
        # the recorder names its file, e.g. with the scan number, as it
        # would write it, but the blissdata writer saves the scan file
        return {self.filename: next(iter(h5maps.values()))}

    def start(self, scan_info, snapshot):
        """ returns the h5maps of the scan, before the scan is prepared

        It opens the entry of the first NXS recorder in the h5map mode,
        i.e. runs its INIT datasources.  FINAL fields are added by
        :meth:`end`.  Without ``save`` and ``filename`` in *scan_info*
        no h5maps are built and the NXS recorders write their files.

        :param scan_info: the scan info, without ``h5maps``
        :type scan_info: :obj:`dict` <:obj:`str`, `any`>
        :param snapshot: the pre-scan snapshot
        :type snapshot: :obj:`list` <:obj:`dict` <:obj:`str`, `any`>>
        :returns: ``{file name: h5map}``
        :rtype: :obj:`dict` <:obj:`str`, `any`>
        """
        self.recorders = []
        self.owned = []
        self.filename = scan_info.get("filename")
        if not scan_info.get("save") or not self.filename:
            # the scan is not saved by the blissdata writer, so the NXS
            # recorders write their files themselves
            return {}
        gscan = self._gscan()
        self.recordlist = gscan.data
        self.streams = StreamResolver(scan_info.get("datadesc", {}))
        # one file per scan is saved by the blissdata writer
        self.recorders = self._scan_recorders(gscan)[:1]
        if not self.recorders:
            self.recorders = self._new_recorders()
            self.owned = list(self.recorders)
        if not self.recorders:
            raise Exception(
                "NXSH5MapBuilder: no NeXus file in ScanFile")
        try:
            for rec in self.recorders:
                rec.enable_h5map(self.filename)
                rec.startRecordList(self.recordlist)
            return self._h5maps(skip=["FINAL"])
        except Exception:
            # the recorders write the files themselves
            for rec in self.recorders:
                rec.disable_h5map()
            self.recorders = []
            self.owned = []
            raise

    def end(self, scan_info):
        """ returns the final h5maps before the scan closes

        The scan data handler has already closed the entries of its
        recorders, i.e. run their FINAL datasources.

        :param scan_info: the final scan info
        :type scan_info: :obj:`dict` <:obj:`str`, `any`>
        :returns: ``{file name: h5map}``
        :rtype: :obj:`dict` <:obj:`str`, `any`>
        """
        for rec in self.owned:
            rec.endRecordList(self.recordlist)
        self.owned = []
        return self._h5maps()

"""Scratch space for a running export job."""

import shutil
import tempfile


class ExportJob:
    def __init__(self):
        self.workdir = None

    def start(self):
        """Create the scratch directory and return its path."""
        workdir = tempfile.mkdtemp(prefix="export-")
        return workdir

    def close(self):
        """Remove the scratch directory."""
        if self.workdir:
            shutil.rmtree(self.workdir)

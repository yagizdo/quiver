import os
import shutil
import unittest

from app.export import ExportJob


class ExportJobTest(unittest.TestCase):
    def test_start_creates_directory(self):
        job = ExportJob()
        path = job.start()
        self.addCleanup(shutil.rmtree, path, True)
        self.assertTrue(os.path.isdir(path))

    def test_close_after_start(self):
        job = ExportJob()
        path = job.start()
        self.addCleanup(shutil.rmtree, path, True)
        job.close()

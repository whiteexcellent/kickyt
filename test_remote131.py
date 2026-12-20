"""Verify every receipt against read-only YouTube fixtures before proceeding."""
import unittest
from unittest.mock import patch
import durable
import test_queue_integrity as common

class Remote131(unittest.TestCase):
    setUp = common.ReceiptGuards.setUp
    run_job = common.ReceiptGuards.run_job

    def test_invalid_duration_prevents_cleanup(self):
        durable.write_meta(self.d,self.meta)
        self.good["contentDetails"]["duration"]="PT2S"
        self.assertEqual(self.run_job()["state"],"needs_review")
        self.assertTrue(self.p.exists())

    def test_second_verification_detects_changed_size(self):
        durable.write_meta(self.d,self.meta)
        self.reply.side_effect=[{"items":[self.good]},{"items":[dict(self.good,fileDetails={"fileSize":"99"})]}]
        self.assertEqual(self.run_job()["state"],"needs_review")
        self.assertTrue(self.p.exists())

    def test_rejected_first_part_blocks_second(self):
        (self.d/"video_01.mp4").write_bytes(b"clip")
        durable.write_meta(self.d,self.meta)
        self.good["status"].update(uploadStatus="rejected", rejectionReason="length")
        row=self.run_job()
        self.assertEqual(row["state"],"needs_review")
        self.assertIn("length",row["error"])
        self.send.assert_called_once()

    def test_missing_size_waits_before_next_part_then_resumes_once(self):
        (self.d/"video_01.mp4").write_bytes(b"clip")
        durable.write_meta(self.d,self.meta)
        self.send.side_effect=[self.vid,"other"]
        self.reply.return_value={"items":[dict(self.good,fileDetails={})]}
        row=self.run_job()
        self.assertEqual(row["state"],"merged")
        self.assertTrue(row["verify_after"])
        self.send.assert_called_once()
        durable.write_meta(self.d,dict(row,verify_after=0))
        self.reply.return_value={"items":[self.good,dict(self.good,id="other")]}
        self.assertEqual(self.run_job()["state"],"done")
        self.assertEqual(self.send.call_count,2)

    def test_iso_duration(self):
        self.assertEqual(durable._remote_duration("PT11H2M3.5S"),39723.5)
        self.assertIsNone(durable._remote_duration("PT0S"))

"""Local trim control checks and silent source guard."""
import shutil
import subprocess
import unittest
from unittest.mock import patch
from pathlib import Path

import extras


class ClipRanges(unittest.TestCase):
    def test_refuse_normalization_of_silent_source(self):
        with patch.object(extras, "_duration", return_value=4), \
             patch("media.quality", return_value={"audio":False}), \
             patch.object(extras, "encode_video") as encode:
            with self.assertRaisesRegex(ValueError,"Ses kanalı"):
                extras.export_clip("mock.mp4",0,3,normalize=True)
            encode.assert_not_called()

    @unittest.skipUnless(shutil.which("node"),"node")
    def test_bound_trim_sliders(self):
        js=Path(__file__).with_name("p2.html").read_text(encoding="utf8").split("<script>")[1].split("</script>")[0]
        subprocess.run(["node"],input="""
        global.window=global;
        const fields={},assert=require('node:assert/strict');
        global.document={getElementById(id){return fields[id]??={content:{cloneNode(){}},style:{},append(){}}}};
        global.fetch=async()=>({ok:true,json:async()=>({video_duration:20.5,fps:60,duration:20.52,audio:false})});
        """+js+"""
        (async()=>{
          fields.extraVideo.value="test";
          fields.extraVideo.onchange();
          await fields.clipInspect.onclick();
          assert.equal(fields.clipNormalize.disabled,true);
          fields.cutTrim.onclick();
          assert.equal(+fields.clipStart.value,5);
          assert.equal(+fields.clipEnd.value,15.5);
          fields.cutFrom.value=19;
          fields.cutFrom.oninput();
          assert.equal(+fields.clipStart.value,15.499);
          fields.cutReset.onclick();
          assert.equal(+fields.clipStart.value,0);
          assert.equal(+fields.clipEnd.value,20.5);
        })().catch(e=>{console.error(e);process.exitCode=1});
        """,encoding="utf8",check=True,timeout=15)

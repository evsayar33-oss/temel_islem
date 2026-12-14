import hashlib,io,json,unittest,zipfile
from datetime import date,timedelta,datetime,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from prospective import register,midnight
from prospective_witness import manifest,verify,record,FILE,digest,audit,verify_archived
from research_context import atomic,canonical
from test_prospective import seed

class WitnessTests(unittest.TestCase):
    def test_exact_lock_and_server_timestamp(self):
        with TemporaryDirectory() as d:
            root=Path(d);day=date(2026,1,1);key=seed(root,day)
            register(root,midnight(day))
            repo="owner/repo";m=manifest(root,[key+".json"],repo,7,1)
            buf=io.BytesIO()
            with zipfile.ZipFile(buf,"w") as z:z.writestr(FILE,canonical(m))
            raw=buf.getvalue();out=root/FILE;atomic(out,m)
            record(root,out,"23",digest(raw))
            receipt=json.loads((root/"research_reviews/prospective/witnesses/23.json").read_text())
            meta={"id":23,"name":"prospective-lock-witness-7-1","workflow_run":{"id":7},
                  "digest":"sha256:"+digest(raw),"size_in_bytes":len(raw),"expired":False,
                  "created_at":"2026-01-01T12:00:00+00:00"}
            result=verify(root,repo,receipt,meta,raw)
            self.assertEqual(result["status"],"GITHUB_SERVER_PUBLICATION_BEFORE_START")
            self.assertFalse(result["independent_tsa_attested"])
            self.assertFalse(result["trade_authorized"])
            late=verify(root,repo,receipt,dict(meta,created_at="2026-01-02T00:00:00+00:00"),raw)
            self.assertEqual(late["status"],"LATE_OR_INCONSISTENT_WITNESS")
            for bad in (dict(meta,digest="sha256:"+"0"*64),dict(meta,expired=True),dict(meta,workflow_run={"id":8})):
                with self.assertRaises(ValueError):verify(root,repo,receipt,bad,raw)
            with self.assertRaises(ValueError):verify(root,repo,receipt,meta,raw+b" ")
            tag="evidence-archive-0"
            guardian={"repository":repo,"release_tag":tag,"round_trip_verified":True,
                      "artifact":meta,"sha256":digest(raw),"bytes":len(raw)}
            guardian_raw=canonical(guardian).encode()
            files={"artifact-23.json":guardian_raw,"artifact-23.zip":raw}
            assets=[{"name":n,"size":len(x),"state":"uploaded","digest":"sha256:"+digest(x)}
                    for n,x in files.items()]
            def reader(endpoint):
                if "/actions/artifacts/" in endpoint:return json.dumps(dict(meta,expired=True)).encode()
                return json.dumps({"assets":assets}).encode()
            def download(r,t,n):
                self.assertEqual((r,t),(repo,tag))
                return files[n]
            checked=audit(root,repo,reader,download)
            row=checked["rows"][0]
            self.assertEqual(row["status"],"ARCHIVED_SERVER_CLOCK_RECEIPT_MATCHED")
            self.assertFalse(row["live_server_metadata_verified"])
            self.assertFalse(row["independent_tsa_attested"])
            files["artifact-23.zip"]=b"x"*len(raw)
            self.assertEqual(audit(root,repo,reader,download)["rows"][0]["status"],"WITNESS_UNVERIFIED")

if __name__=="__main__":unittest.main()

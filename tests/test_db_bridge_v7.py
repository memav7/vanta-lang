import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from vanta.__main__ import native_library
from vanta.db_bridge import load_database_manifest,database_natives
from vanta.lang import run

class DatabaseBridgeV7(unittest.TestCase):
    def test_named_read_and_no_sql_from_source(self):
        with tempfile.TemporaryDirectory() as d:
            db=Path(d)/'ledger.db'
            with sqlite3.connect(db) as c:
                c.execute('create table ledger(id integer primary key, merchant text, amount integer)')
                c.executemany('insert into ledger(merchant,amount) values(?,?)',[('m1',100),('m1',250),('m2',999)])
            manifest=Path(d)/'db.json'
            config={'profiles':[{'name':'analytics','driver':'sqlite','database':str(db)}],
            'credentials':{},'reads':[{'profile':'analytics','operation':'amounts',
            'sql':'select amount from ledger where merchant=? order by id','params':['String'],'columns':[['amount','Int']]}]}
            manifest.write_text(json.dumps(config))
            natives=native_library()
            natives.update(database_natives(load_database_manifest(manifest)))
            out=io.StringIO()
            run('fn main(){print(packedSum(dbReadIntsByText("analytics","amounts",["m1"])));print(packedCount(dbReadIntsByText("analytics","amounts",["m1 OR 1=1"])));}',natives=natives,output=out)
            self.assertEqual(out.getvalue(),'350\n0\n')
            config['credentials']={'bad':{'token':'literal-secret'}}
            manifest.write_text(json.dumps(config))
            with self.assertRaises(ValueError):load_database_manifest(manifest)
            config['credentials']={}
            config['profiles'][0]['read_only']=False
            manifest.write_text(json.dumps(config))
            with self.assertRaises(ValueError):load_database_manifest(manifest)

"""Fake-provider contracts only; no vendor service is contacted."""
import unittest
from unittest.mock import patch
from vanta.database import DatabaseError
from vanta.nosql import NoSQLProfile, NoSQLRegistry


class NoSQLContracts(unittest.TestCase):
    def credentials(self, ref):
        self.assertEqual(ref,"ref")
        return {"user":"operator","password":"test-placeholder"}

    def test_bounded_redis_prefix_and_close(self):
        calls=[]
        class Client:
            def getrange(self,key,start,end):
                calls.append((key,start,end))
                if key.endswith("large"):return b"12345"
                if key.endswith("missing"):return b""
                return b"abc"
            def close(self):calls.append("closed")
        registry=NoSQLRegistry(self.credentials,redis_factory=lambda p,s:Client())
        registry.add_profile(NoSQLProfile("cache","redis","redis.internal",6379,"ref",0))
        registry.register_redis_get("cache","get","user:feature:",max_bytes=4)
        self.assertEqual(registry.redis_get("cache","get","abc"),b"abc")
        self.assertEqual(calls,[("user:feature:abc",0,4),"closed"])
        self.assertEqual(registry.redis_get("cache","get","missing"),b"")
        with self.assertRaises(DatabaseError):registry.redis_get("cache","get","large")
        self.assertEqual(calls[-1],"closed")
        count=len(calls)
        for key in ("x:y","../abc","a b","*"):
            with self.assertRaises(DatabaseError):registry.redis_get("cache","get",key)
        self.assertEqual(len(calls),count)
        self.assertFalse(registry.driver_status()[1].transactions)

    def test_fixed_mongo_filter_projection_and_types(self):
        calls=[]
        class Client:
            def __getitem__(self,key):
                calls.append(("item",key));return self
            def find_one(self,filter,*,projection,max_time_ms):
                calls.append((filter,projection,max_time_ms))
                if filter["customer"]["$eq"]=="missing":return None
                if filter["customer"]["$eq"]=="bad":return {"amount":"not int"}
                return {"amount":90}
            def close(self):calls.append("closed")
        registry=NoSQLRegistry(self.credentials,mongo_factory=lambda p,s:Client())
        registry.add_profile(NoSQLProfile("profiles","mongodb","mongo.internal",27017,"ref","users"))
        registry.register_mongo_find_one("profiles","amount","approved","customer",str,(("amount",int),))
        self.assertEqual(registry.mongo_find_one("profiles","amount","$eq"),(90,))
        self.assertEqual(calls,[("item","users"),("item","approved"),({"customer":{"$eq":"$eq"}},{"amount":1,"_id":0},5000),"closed"])
        self.assertIsNone(registry.mongo_find_one("profiles","amount","missing"))
        with self.assertRaises(DatabaseError):registry.mongo_find_one("profiles","amount","bad")
        self.assertEqual(calls[-1],"closed")
        n=len(calls)
        with self.assertRaises(DatabaseError):registry.mongo_find_one("profiles","amount",{"$gt":""})
        self.assertEqual(len(calls),n)

    def test_invalid_profiles_and_registered_operations(self):
        registry=NoSQLRegistry(self.credentials)
        for profile in (
            NoSQLProfile("cache","redis","redis://host",0,"ref",0),
            NoSQLProfile("cache","redis","host",0,"ref",16),
            NoSQLProfile("cache","mongodb","host",0,"ref",0),
        ):
            with self.assertRaises(DatabaseError):registry.add_profile(profile)
        registry.add_profile(NoSQLProfile("cache","redis","host",0,"ref",0))
        with self.assertRaises(DatabaseError):registry.register_redis_get("cache","x","badprefix")
        registry.register_redis_get("cache","x","good:")
        with patch("vanta.nosql.importlib.util.find_spec",return_value=None):
            with self.assertRaisesRegex(DatabaseError,"driver unavailable"):registry.redis_get("cache","x","a")

    def test_redacted_vendor_failure(self):
        class Client:
            def getrange(self,*args):raise RuntimeError("secret data")
            def close(self):pass
        registry=NoSQLRegistry(self.credentials, redis_factory=lambda p,s:Client())
        registry.add_profile(NoSQLProfile("cache","redis","host",0,"ref",0))
        registry.register_redis_get("cache","x","good:")
        with self.assertRaises(DatabaseError) as exc:registry.redis_get("cache","x","a")
        self.assertNotIn("secret data",str(exc.exception))


if __name__ == "__main__":
    unittest.main()

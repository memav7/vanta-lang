#include "tls_transport.hpp"
#include <openssl/evp.h>
#include <openssl/ec.h>
#include <iostream>
#include <algorithm>
#include <functional>
#include <memory>
#include <random>
#include <vector>
#include <cstring>
#include <limits>

namespace {
using Key=std::unique_ptr<EVP_PKEY,decltype(&EVP_PKEY_free)>;
using Cert=std::unique_ptr<X509,decltype(&X509_free)>;
using KeyCtx=std::unique_ptr<EVP_PKEY_CTX,decltype(&EVP_PKEY_CTX_free)>;
using Ext=std::unique_ptr<X509_EXTENSION,decltype(&X509_EXTENSION_free)>;
struct CertKey{Key key{nullptr,EVP_PKEY_free};Cert cert{nullptr,X509_free};};
std::size_t checks=0;
void expect(bool ok,const char* msg) {
    ++checks;
    if(!ok)throw std::runtime_error(msg);
}
template<class Fn>void rejects(Fn fn,const char* msg) {
    try{fn();}
    catch(const vt::Error&){++checks;return;}
    throw std::runtime_error(msg);
}
Key keygen() {
    KeyCtx ctx(EVP_PKEY_CTX_new_id(EVP_PKEY_EC,nullptr),EVP_PKEY_CTX_free);
    vt::need(bool(ctx)&&EVP_PKEY_keygen_init(ctx.get())==1&&
             EVP_PKEY_CTX_set_ec_paramgen_curve_nid(ctx.get(),NID_X9_62_prime256v1)==1,
             "test key generation setup failed");
    EVP_PKEY* key=nullptr;
    vt::need(EVP_PKEY_keygen(ctx.get(),&key)==1,"test key generation failed");
    return Key(key,EVP_PKEY_free);
}
void extension(X509* cert,X509* issuer,int nid,const char* s) {
    X509V3_CTX ctx{};
    X509V3_set_ctx_nodb(&ctx);
    X509V3_set_ctx(&ctx,issuer,cert,nullptr,nullptr,0);
    Ext ext(X509V3_EXT_conf_nid(nullptr,&ctx,nid,s),X509_EXTENSION_free);
    vt::need(ext&&X509_add_ext(cert,ext.get(),-1)==1,"test cert extension failed");
}
CertKey issue(const char* name,long serial,const CertKey* ca=nullptr,bool san=true){
    CertKey pair;
    pair.key=keygen();
    pair.cert.reset(X509_new());
    auto cert=pair.cert.get();
    vt::need(cert&&X509_set_version(cert,2)==1&&ASN1_INTEGER_set(X509_get_serialNumber(cert),serial)==1&&
             X509_gmtime_adj(X509_getm_notBefore(cert),-3600)&&X509_gmtime_adj(X509_getm_notAfter(cert),86400)&&
             X509_set_pubkey(cert,pair.key.get())==1,"test cert setup failed");
    auto subj=X509_get_subject_name(cert);
    vt::need(subj&&X509_NAME_add_entry_by_txt(subj,"CN",MBSTRING_ASC,
        reinterpret_cast<const unsigned char*>(name),-1,-1,0)==1,"test cert subject failed");
    auto issuer=ca?ca->cert.get():cert;
    vt::need(X509_set_issuer_name(cert,X509_get_subject_name(issuer))==1,"test cert issuer failed");
    if(ca){
        extension(cert,issuer,NID_basic_constraints,"critical,CA:FALSE");
        extension(cert,issuer,NID_key_usage,"critical,digitalSignature");
        extension(cert,issuer,NID_ext_key_usage,"serverAuth");
        if(san){
            std::string alt="DNS:"+std::string(name);
            extension(cert,issuer,NID_subject_alt_name,alt.c_str());
        }
    } else {
        extension(cert,issuer,NID_basic_constraints,"critical,CA:TRUE,pathlen:0");
        extension(cert,issuer,NID_key_usage,"critical,keyCertSign,cRLSign");
    }
    vt::need(X509_sign(cert,ca?ca->key.get():pair.key.get(),EVP_sha256())>0,"test cert signing failed");
    return pair;
}
std::size_t shuttle(vt::TlsEndpoint& from,vt::TlsEndpoint& to,std::size_t fragment=16384){
    std::array<vt::Byte,vt::TlsChunk> buf{};
    const auto take=std::min({buf.size(),fragment,from.ciphertextPending(),to.ciphertextWritable()});
    if(!take)return 0;
    const auto pulled=from.pullCiphertext(buf.data(),take);
    const auto pushed=to.pushCiphertext(buf.data(),pulled);
    if(pulled!=take||pushed!=pulled)throw std::runtime_error("test transport invariant");
    return take;
}
void pump(vt::TlsEndpoint& one,vt::TlsEndpoint& two,std::size_t fragment=16384) {
    shuttle(one,two,fragment);shuttle(two,one,fragment);
}
void handshake(vt::TlsEndpoint& client,vt::TlsEndpoint& server,std::size_t fragment=16384) {
    for(int i=0;i<10000;++i){
        if(!client.connected())client.handshake();
        if(!server.connected())server.handshake();
        pump(client,server,fragment);
        if(client.connected()&&server.connected())return;
    }
    throw std::runtime_error("test handshake pump did not complete");
}
struct Session {
    vt::TlsEndpoint client,server;
    Session(const vt::TlsContext& c,const vt::TlsContext& s,std::size_t cap=vt::DefaultCipherBuffer,
            const char* host="vanta.test")
        :client(c,host,cap),server(s,"",cap){}
};
std::vector<vt::Byte> pattern(std::size_t size){
    std::mt19937 random(2949);std::vector<vt::Byte> out(size);
    for(auto& b:out)b=static_cast<vt::Byte>(random());
    return out;
}
bool send(vt::TlsEndpoint& from,vt::TlsEndpoint& to,const std::vector<vt::Byte>& src,std::size_t fragment=16384) {
    auto out=std::vector<vt::Byte>(src.size());
    std::size_t sent=0,read=0;
    bool saw_backpressure=false;
    for(std::size_t i=0;i<200000 && (read<src.size()||from.hasPendingPlaintext());++i) {
        if(sent<src.size()){
            auto r=from.writePlain(src.data()+sent,src.size()-sent);
            sent+=r.count;
            saw_backpressure|=r.status==vt::Status::want_read||r.status==vt::Status::want_write;
        } else if(from.hasPendingPlaintext()){
            const auto status=from.flush();
            saw_backpressure|=status==vt::Status::want_read||status==vt::Status::want_write;
        }
        pump(from,to,fragment);
        if(read<src.size()){
            const auto r=to.readPlain(out.data()+read,std::min<std::size_t>(src.size()-read,777));
            read+=r.count;
        }
    }
    expect(sent==src.size()&&read==src.size()&&!from.hasPendingPlaintext(),"TLS send incomplete");
    expect(src==out,"TLS payload differs");
    return saw_backpressure;
}
void cleanClose(Session& s) {
    auto x=s.client.shutdown();
    expect(x!=vt::Status::closed,"shutdown unexpectedly complete");
    for(int i=0;i<1000;++i){
        pump(s.client,s.server,113);
        if(!s.server.closed())s.server.shutdown();
        pump(s.client,s.server,113);
        if(!s.client.closed())s.client.shutdown();
        if(s.server.closed()&&s.client.closed())break;
    }
    expect(s.server.closed()&&s.client.closed(),"TLS close_notify exchange failed");
    s.client.transportEof();s.server.transportEof();
    vt::Byte b{};
    expect(s.client.readPlain(&b,1).status==vt::Status::closed,"TLS closed read");
    rejects([&](){s.client.writePlain(&b,1);},"TLS accepted plaintext after close");
}
}
#ifndef VANTA_TLS_TEST_HELPERS_ONLY
int main(){
    try {
        auto root=issue("Ephemeral Vanta test CA",1);
        auto leaf=issue("vanta.test",2,&root);
        auto rogue=issue("Unrelated ephemeral test CA",3);
        const auto c=vt::TlsContext::client(root.cert.get());
        const auto s=vt::TlsContext::server(leaf.cert.get(),leaf.key.get());
        auto wrongTrust=vt::TlsContext::client(rogue.cert.get());
        rejects([&](){vt::TlsContext::client(nullptr);},"TLS allowed absent trust");
        rejects([&](){vt::TlsContext::server(leaf.cert.get(),rogue.key.get());},"TLS accepted mismatched key");
        for(auto name:{"","127.0.0.1","a..b","-a.test","a-.test","a.test.","x y.test"})
            rejects([&](){vt::TlsEndpoint bad(c,name);},"TLS allowed invalid DNS name");
        rejects([&](){vt::TlsEndpoint x(c,"vanta.test",4095);},"TLS allowed too-small buffer");
        rejects([&](){vt::TlsEndpoint x(c,"vanta.test",vt::MaxCipherBuffer+1);},"TLS allowed too-large buffer");
        {
            vt::TlsEndpoint x(c,"vanta.test",4096);
            auto bytes=pattern(8192);
            expect(x.pushCiphertext(bytes.data(),bytes.size())==4096,"TLS input queue cap");
            expect(x.ciphertextWritable()==0,"TLS input queue unexpectedly writable");
            expect(x.pushCiphertext(bytes.data(),1)==0,"TLS input queue exceeded cap");
        }
        {
            Session small(c,s,4096);
            vt::Byte x{};
            rejects([&](){small.client.writePlain(&x,1);},"TLS allowed early plaintext write");
            rejects([&](){small.client.readPlain(&x,1);},"TLS allowed early plaintext read");
            handshake(small.client,small.server,71);
            expect(small.client.connected()&&small.server.connected(),"TLS handshake incomplete");
            auto payload=pattern(256*1024+101);
            expect(send(small.client,small.server,payload,257),"TLS did not report backpressure");
            expect(send(small.server,small.client,payload,307),"TLS did not report reverse backpressure");
            cleanClose(small);
        }
        {
            Session session(c,s);
            handshake(session.client,session.server);
            const auto payload=pattern(512*1024+9);
            send(session.client,session.server,payload);
            cleanClose(session);
        }
        {
            Session bad(c,s,65536,"wrong.test");
            rejects([&](){handshake(bad.client,bad.server);},"TLS accepted wrong DNS hostname");
            expect(bad.client.failed(),"TLS authentication did not latch failure");
            rejects([&](){bad.client.handshake();},"TLS allowed failed handshake retry");
        }
        {
            auto legacy=issue("vanta.test",4,&root,false);
            auto legacy_server=vt::TlsContext::server(legacy.cert.get(),legacy.key.get());
            Session bad(c,legacy_server);
            rejects([&](){handshake(bad.client,bad.server);},"TLS used legacy CN fallback");
        }
        {
            auto wildcard=issue("*.test",5,&root);
            auto wildcard_server=vt::TlsContext::server(wildcard.cert.get(),wildcard.key.get());
            Session bad(c,wildcard_server);
            rejects([&](){handshake(bad.client,bad.server);},"TLS accepted wildcard identity");
        }
        {
            Session bad(wrongTrust,s);
            rejects([&](){handshake(bad.client,bad.server);},"TLS accepted untrusted CA");
            expect(bad.client.failed(),"TLS trust failure did not latch");
        }
        {
            // Tamper with one encrypted application record, not plaintext.
            Session session(c,s);
            handshake(session.client,session.server);
            const auto plaintext=pattern(128);
            expect(session.client.writePlain(plaintext.data(),plaintext.size()).count==plaintext.size(),"TLS tamper setup write");
            std::vector<vt::Byte> ciphertext(session.client.ciphertextPending());
            expect(session.client.pullCiphertext(ciphertext.data(),ciphertext.size())==ciphertext.size(),"TLS tamper setup read");
            expect(ciphertext.size()>plaintext.size(),"TLS ciphertext framing");
            ciphertext.back()^=1;
            expect(session.server.pushCiphertext(ciphertext.data(),ciphertext.size())==ciphertext.size(),"TLS tamper setup feed");
            std::array<vt::Byte,256> out{};
            rejects([&](){session.server.readPlain(out.data(),out.size());},"TLS accepted tampered record");
            expect(session.server.failed(),"TLS integrity failure not latched");
            rejects([&](){session.server.readPlain(out.data(),out.size());},"TLS accepted read after authentication failure");
        }
        {
            Session session(c,s);
            handshake(session.client,session.server);
            const auto plaintext=pattern(128);
            session.client.writePlain(plaintext.data(),plaintext.size());
            std::vector<vt::Byte> ciphertext(session.client.ciphertextPending());
            session.client.pullCiphertext(ciphertext.data(),ciphertext.size());
            expect(ciphertext.size()>8,"TLS truncation setup");
            expect(session.server.pushCiphertext(ciphertext.data(),ciphertext.size()-8)==ciphertext.size()-8,"TLS truncation setup feed");
            session.server.transportEof();
            std::array<vt::Byte,256> out{};
            rejects([&](){session.server.readPlain(out.data(),out.size());},"TLS accepted truncated record");
            expect(session.server.failed(),"TLS truncation not latched");
        }
        {
            Session session(c,s);
            handshake(session.client,session.server);
            session.server.transportEof();
            vt::Byte out{};
            rejects([&](){session.server.readPlain(&out,1);},"TLS accepted missing close_notify");
        }
        std::cout<<"TLS 1.3 transport tests passed: "<<checks<<" checks; "<<OpenSSL_version(OPENSSL_VERSION)<<"\n";
    } catch(const std::exception& e){
        std::cerr<<"TLS test failure: "<<e.what()<<"\n";return 1;
    }
}
#endif

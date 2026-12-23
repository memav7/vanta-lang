#pragma once
// TLS 1.3 host primitive over caller-owned trusted byte transport. No DNS,
// dialer, HTTP protocol, application auth, or security policy for remote
// endpoints. One thread owns each endpoint. No keys are embedded in code.
// OpenSSL owns all cryptography and cert verification.
#include <openssl/ssl.h>
#include <openssl/err.h>
#include <openssl/x509v3.h>
#include <openssl/crypto.h>
#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>
#include <utility>

namespace vt {
using Byte = std::uint8_t;
struct Error : std::runtime_error { using std::runtime_error::runtime_error; };
inline void need(bool ok, const char* what) { if(!ok) throw Error(what); }
inline constexpr std::size_t TlsChunk=16*1024;
inline constexpr std::size_t DefaultCipherBuffer=64*1024;
inline constexpr std::size_t MaxCipherBuffer=1024*1024;
enum class Status { ready, want_read, want_write, closed };
struct IoResult {
    Status status;
    std::size_t count=0;
};

class TlsContext {
    std::shared_ptr<SSL_CTX> ctx_;
    bool server_;
    explicit TlsContext(bool server) :
        ctx_(SSL_CTX_new(server?TLS_server_method():TLS_client_method()),SSL_CTX_free),
        server_(server) {
        need(bool(ctx_),"TLS context initialization failed");
        auto c=ctx_.get();
        need(SSL_CTX_set_min_proto_version(c,TLS1_3_VERSION)==1 &&
             SSL_CTX_set_max_proto_version(c,TLS1_3_VERSION)==1,
             "TLS 1.3 policy setup failed");
        need(SSL_CTX_set_ciphersuites(c,"TLS_AES_128_GCM_SHA256:TLS_AES_256_GCM_SHA384:TLS_CHACHA20_POLY1305_SHA256")==1,
             "TLS cipher suite configuration failed");
        SSL_CTX_set_options(c,SSL_OP_NO_COMPRESSION | SSL_OP_NO_RENEGOTIATION);
        SSL_CTX_set_session_cache_mode(c,SSL_SESS_CACHE_OFF);
        need(SSL_CTX_set_num_tickets(c,0)==1,"TLS session policy setup failed");
        need(SSL_CTX_set_max_early_data(c,0)==1,"TLS early-data policy setup failed");
        SSL_CTX_set_verify_depth(c,8);
        SSL_CTX_set_max_cert_list(c,128*1024);
        // Only certificate-authenticated server; client authorization, or
        // mTLS extensions, must be provided separately.
        SSL_CTX_set_verify(c,server?SSL_VERIFY_NONE:SSL_VERIFY_PEER,nullptr);
    }
    friend class TlsEndpoint;
public:
    // Trust anchor(s) are injected by a trusted host, not accepted from
    // untrusted traffic; host CA choice determines authentication boundary.
    static TlsContext client(X509* trusted_ca) {
        need(trusted_ca!=nullptr,"TLS trust anchor required");
        TlsContext c(false);
        need(X509_STORE_add_cert(SSL_CTX_get_cert_store(c.ctx_.get()), trusted_ca)==1,
             "TLS trust configuration failed");
        return c;
    }
    static TlsContext clientSystemTrust() {
        TlsContext c(false);
        need(SSL_CTX_set_default_verify_paths(c.ctx_.get())==1,"TLS system trust configuration failed");
        return c;
    }
    static TlsContext server(X509* cert, EVP_PKEY* key, const std::vector<X509*>& intermediates={}) {
        need(cert&&key&&intermediates.size()<=8,"TLS server identity required");
        TlsContext c(true);
        need(SSL_CTX_use_certificate(c.ctx_.get(),cert)==1 &&
             SSL_CTX_use_PrivateKey(c.ctx_.get(),key)==1 &&
             SSL_CTX_check_private_key(c.ctx_.get())==1,"TLS server identity failed");
        for(auto* ca:intermediates)
            need(ca&&SSL_CTX_add1_chain_cert(c.ctx_.get(),ca)==1,"TLS server chain configuration failed");
        return c;
    }
};

class TlsEndpoint {
    // SSL owns the internal side of the BIO pair; this host owns wire_.
    std::unique_ptr<SSL,decltype(&SSL_free)> ssl_{nullptr,SSL_free};
    std::unique_ptr<BIO,decltype(&BIO_free)> wire_{nullptr,BIO_free};
    std::array<Byte,TlsChunk> pending_write_{}, pending_read_{};
    std::size_t write_count_=0, read_len_=0, read_pos_=0;
    bool server_, connected_=false, failed_=false, eof_=false, shutting_=false, peer_closed_=false, closed_=false;
    Status write_status_=Status::ready;
    void checkLive() const { need(!failed_, "TLS endpoint failed"); }
    void clearPlaintext() noexcept {
        OPENSSL_cleanse(pending_write_.data(),pending_write_.size());
        OPENSSL_cleanse(pending_read_.data(),pending_read_.size());
        write_count_=read_len_=read_pos_=0;
    }
    [[noreturn]] void fail(const char* msg) {
        failed_=true;
        clearPlaintext();
        // Generic, non-secret diagnostics. Do not log the OpenSSL error
        // stack, peer input, certificate subjects or plaintext.
        ERR_clear_error();
        throw Error(msg);
    }
    Status classify(int rc, const char* operation) {
        // SSL_get_error requires the original return and a clean OpenSSL
        // error queue before the operation; callers clear it before invoking.
        int e=SSL_get_error(ssl_.get(),rc);
        if(e==SSL_ERROR_WANT_READ) return Status::want_read;
        if(e==SSL_ERROR_WANT_WRITE) return Status::want_write;
        if(e==SSL_ERROR_ZERO_RETURN) {
            peer_closed_=true;
            return Status::closed;
        }
        fail(operation);
    }
    static bool dnsName(std::string_view s) {
        if(s.empty()||s.size()>253||s.back()=='.') return false;
        std::size_t label=0;
        bool alpha=false;
        char prev='.';
        for(char c:s) {
            if(c=='.') {
                if(label==0||prev=='-')return false;
                label=0;
            } else {
                const bool isalpha=(c>='a'&&c<='z')||(c>='A'&&c<='Z');
                alpha=alpha||isalpha;
                if(!isalpha&&!(c>='0'&&c<='9')&&c!='-')return false;
                if((label==0&&c=='-')||++label>63)return false;
            }
            prev=c;
        }
        // This API explicitly accepts DNS names, not IP literals.
        return alpha&&label&&prev!='-';
    }
public:
    explicit TlsEndpoint(const TlsContext& context, std::string_view expected_dns={},
                         std::size_t cipher_capacity=DefaultCipherBuffer)
        : server_(context.server_) {
        need(context.ctx_&&cipher_capacity>=4096&&cipher_capacity<=MaxCipherBuffer,
             "TLS encrypted buffer policy");
        need(server_?expected_dns.empty():dnsName(expected_dns),"TLS DNS identity required");
        ssl_.reset(SSL_new(context.ctx_.get()));
        need(bool(ssl_),"TLS endpoint initialization failed");
        BIO *internal=nullptr,*external=nullptr;
        int made=BIO_new_bio_pair(&internal,cipher_capacity,&external,cipher_capacity);
        std::unique_ptr<BIO,decltype(&BIO_free)> ownInternal(internal,BIO_free);
        wire_.reset(external);
        need(made==1 && internal && external,"TLS bounded BIO setup failed");
        SSL_set_bio(ssl_.get(),ownInternal.release(),internal);
        // No partial-write flag: keep staged buffer address and size identical
        // if SSL_write_ex must be retried after WANT_READ/WANT_WRITE.
        if(server_)SSL_set_accept_state(ssl_.get());
        else {
            const std::string name(expected_dns);
            SSL_set_connect_state(ssl_.get());
            SSL_set_hostflags(ssl_.get(),X509_CHECK_FLAG_NO_WILDCARDS |
                                         X509_CHECK_FLAG_NEVER_CHECK_SUBJECT);
            need(SSL_set_tlsext_host_name(ssl_.get(),name.c_str())==1 &&
                 SSL_set1_host(ssl_.get(),name.c_str())==1,"TLS hostname policy failed");
        }
    }
    TlsEndpoint(const TlsEndpoint&)=delete;
    TlsEndpoint& operator=(const TlsEndpoint&)=delete;
    TlsEndpoint(TlsEndpoint&&)=delete;
    TlsEndpoint& operator=(TlsEndpoint&&)=delete;
    ~TlsEndpoint() { clearPlaintext(); }
    bool connected() const noexcept { return connected_&&!failed_; }
    bool failed() const noexcept { return failed_; }
    bool closed() const noexcept { return closed_; }
    bool hasPendingPlaintext() const noexcept { return write_count_!=0; }

    // Nonblocking transport: accepted count may be less than requested;
    // caller retains remainder. Capacity is fixed by BIO_new_bio_pair.
    std::size_t ciphertextWritable() const {
        checkLive();
        if(eof_)return 0;
        return BIO_ctrl_get_write_guarantee(wire_.get());
    }
    std::size_t ciphertextPending() const {
        checkLive();
        return BIO_ctrl_pending(wire_.get());
    }
    std::size_t pushCiphertext(const Byte* data,std::size_t n) {
        checkLive();
        need(!eof_&&(!n||data),"TLS invalid transport input");
        std::size_t take=std::min(n,ciphertextWritable());
        if(!take)return 0;
        int count=BIO_write(wire_.get(),data,static_cast<int>(take));
        if(count<=0)fail("TLS encrypted input failed");
        return static_cast<std::size_t>(count);
    }
    std::size_t pullCiphertext(Byte* data,std::size_t n) {
        checkLive();
        need(!n||data,"TLS invalid transport output");
        std::size_t take=std::min(n,ciphertextPending());
        if(!take)return 0;
        int count=BIO_read(wire_.get(),data,static_cast<int>(take));
        if(count<=0)fail("TLS encrypted output failed");
        return static_cast<std::size_t>(count);
    }
    // Signal underlying transport EOF after all received bytes were fed.
    // OpenSSL rejects EOF without authenticated close_notify (unless caller
    // has already seen a clean close). Application message framing is separate.
    void transportEof() {
        checkLive();
        if(eof_)return;
        if(BIO_shutdown_wr(wire_.get())!=1)fail("TLS EOF signalling failed");
        eof_=true;
    }

    Status handshake() {
        checkLive();
        need(!shutting_&&!closed_,"TLS session closing");
        if(connected_)return Status::ready;
        ERR_clear_error();
        int rc=SSL_do_handshake(ssl_.get());
        if(rc==1) {
            if(SSL_version(ssl_.get())!=TLS1_3_VERSION)fail("TLS version policy failed");
            if(!server_){
                // get_peer_certificate returns an owned reference, including
                // on OpenSSL 1.1.1 (OpenSSL 3 keeps the compatibility alias).
                std::unique_ptr<X509,decltype(&X509_free)> peer(
                    SSL_get_peer_certificate(ssl_.get()),X509_free);
                if(SSL_get_verify_result(ssl_.get())!=X509_V_OK||!peer)
                    fail("TLS peer verification failed");
            }
            connected_=true;
            return Status::ready;
        }
        auto s=classify(rc,"TLS handshake or peer verification failed");
        if(s==Status::closed)fail("TLS peer closed during handshake");
        return s;
    }

    // Retry only the internally retained same plaintext chunk. A "want"
    // result requires feeding peer ciphertext and/or draining output first.
    Status flush() {
        checkLive();
        need(connected_&&!shutting_&&!closed_,"TLS not open for writing");
        if(!write_count_)return peer_closed_?Status::closed:Status::ready;
        if(peer_closed_)fail("TLS peer closed while write pending");
        ERR_clear_error();
        std::size_t consumed=0;
        int rc=SSL_write_ex(ssl_.get(),pending_write_.data(),write_count_,&consumed);
        if(rc==1) {
            if(consumed!=write_count_)fail("TLS write invariant failed");
            OPENSSL_cleanse(pending_write_.data(),write_count_);
            write_count_=0;
            write_status_=Status::ready;
            return Status::ready;
        }
        write_status_=classify(rc,"TLS authenticated write failed");
        if(write_status_==Status::closed)fail("TLS peer closed while write pending");
        return write_status_;
    }
    IoResult writePlain(const Byte* data,std::size_t n) {
        checkLive();
        need(connected_&&!peer_closed_&&!shutting_&&!closed_&&(!n||data),
             "TLS not open for writing");
        if(write_count_) {
            Status current=flush();
            if(current!=Status::ready)return {current,0};
        }
        if(!n)return {Status::ready,0};
        std::size_t take=std::min(n,TlsChunk);
        std::memcpy(pending_write_.data(),data,take);
        write_count_=take;
        // Accepted count includes plaintext retained in this bounded staging
        // buffer, even if not yet encrypted. Caller must drive flush/drain.
        return {flush(),take};
    }

    // No plaintext is surfaced before a complete authenticated handshake.
    // A fixed internal scratch address makes nonblocking retry safe even
    // when the caller changes its own output buffer across reads. This
    // conservative primitive does not interleave SSL_read with a pending
    // SSL_write retry: drain/feed/flush before reads. The host should avoid
    // simultaneous blocked writes with full inbound queues, and provide
    // deadlines/polling and application framing. This is not a full-duplex
    // network scheduler.
    IoResult readPlain(Byte* out,std::size_t capacity) {
        checkLive();
        need(connected_&&(!capacity||out),"TLS invalid application read");
        if(!capacity)return {Status::ready,0};
        if(write_count_)return {write_status_,0};
        auto deliver=[&](){
            std::size_t take=std::min(capacity,read_len_-read_pos_);
            std::memcpy(out,pending_read_.data()+read_pos_,take);
            OPENSSL_cleanse(pending_read_.data()+read_pos_,take);
            read_pos_+=take;
            if(read_pos_==read_len_)read_pos_=read_len_=0;
            return IoResult{Status::ready,take};
        };
        if(read_pos_<read_len_)return deliver();
        if(peer_closed_||closed_)return {Status::closed,0};
        ERR_clear_error();
        std::size_t count=0;
        int rc=SSL_read_ex(ssl_.get(),pending_read_.data(),pending_read_.size(),&count);
        if(rc==1) {
            if(!count||count>pending_read_.size())fail("TLS read invariant failed");
            read_len_=count;
            return deliver();
        }
        return {classify(rc,"TLS authenticated read failed or transport truncated"),0};
    }
    // Start or continue bidirectional authenticated close_notify. Caller
    // must finish pending writes and read all expected application data first.
    Status shutdown() {
        checkLive();
        need(connected_&&write_count_==0&&read_pos_==read_len_,
             "TLS shutdown requires drained plaintext");
        if(closed_)return Status::closed;
        shutting_=true;
        ERR_clear_error();
        int rc=SSL_shutdown(ssl_.get());
        if(rc==1){peer_closed_=closed_=true;return Status::closed;}
        if(rc==0)return Status::want_read;
        auto s=classify(rc,"TLS authenticated shutdown failed");
        if(s==Status::closed){
            // Some OpenSSL paths report ZERO_RETURN after peer alert; the
            // close is complete only when both shutdown flags have been set.
            const auto flags=SSL_get_shutdown(ssl_.get());
            if((flags&SSL_SENT_SHUTDOWN)&&(flags&SSL_RECEIVED_SHUTDOWN)){
                closed_=true;return Status::closed;
            }
            return Status::want_write;
        }
        return s;
    }
};
} // namespace vt

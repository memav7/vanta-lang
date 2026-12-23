// Benchmark only: share ephemeral CA/leaf and transport helpers with tests.
#define VANTA_TLS_TEST_HELPERS_ONLY
#include "../runtime/test_tls_transport.cpp"
#include <chrono>
#include <iomanip>
#include <numeric>
namespace {
using Clock=std::chrono::steady_clock;
double ms(Clock::time_point a,Clock::time_point b) {
    return std::chrono::duration<double,std::milli>(b-a).count();
}
double median(std::vector<double> values) {
    std::sort(values.begin(),values.end());
    return values[values.size()/2];
}
std::size_t transmit(vt::TlsEndpoint& sender,vt::TlsEndpoint& receiver,
                     const std::vector<vt::Byte>& src,std::vector<vt::Byte>& dst) {
    std::size_t sent=0,received=0,encrypted=0;
    for(std::size_t iteration=0;iteration<1000000&&(received<dst.size()||sender.hasPendingPlaintext());++iteration){
        if(sent<src.size()){
            auto res=sender.writePlain(src.data()+sent,src.size()-sent);
            sent+=res.count;
        } else if(sender.hasPendingPlaintext())sender.flush();
        encrypted+=shuttle(sender,receiver,vt::TlsChunk);
        shuttle(receiver,sender,vt::TlsChunk);
        if(received<dst.size()){
            auto res=receiver.readPlain(dst.data()+received,dst.size()-received);
            received+=res.count;
        }
    }
    vt::need(sent==src.size()&&received==dst.size()&&!sender.hasPendingPlaintext(),"benchmark transfer incomplete");
    return encrypted;
}
}
int main(){
    try{
        auto root=issue("Ephemeral Vanta benchmark CA",1);
        auto leaf=issue("vanta.test",2,&root);
        auto c=vt::TlsContext::client(root.cert.get());
        auto s=vt::TlsContext::server(leaf.cert.get(),leaf.key.get());
        constexpr std::size_t bytes=16*1024*1024;
        const auto payload=pattern(bytes);
        std::vector<vt::Byte> output(bytes);
        std::vector<double> handshakes,transfer;
        std::size_t wire=0;
        for(int iteration=0;iteration<11;++iteration){
            Session session(c,s);
            auto start=Clock::now();
            handshake(session.client,session.server);
            auto middle=Clock::now();
            const auto actual_wire=transmit(session.client,session.server,payload,output);
            auto end=Clock::now();
            if(output!=payload)throw std::runtime_error("TLS benchmark plaintext differs");
            if(iteration>=2){
                handshakes.push_back(ms(start,middle));
                transfer.push_back(ms(middle,end));
                wire=actual_wire;
            }
            cleanClose(session);
        }
        std::cout<<std::fixed<<std::setprecision(6)
                 <<"# "<<OpenSSL_version(OPENSSL_VERSION)<<"; in-memory authenticated TLS1.3 BIO transport, no network, 9 median trials (2 warmup)\n"
                 <<"payload_bytes="<<bytes<<" wire_bytes="<<wire
                 <<" median_handshake_ms="<<median(handshakes)
                 <<" median_transfer_ms="<<median(transfer)
                 <<" throughput_mib_s="<<bytes/(1024.0*1024)*1000.0/median(transfer)<<"\n";
    }catch(const std::exception& e){
        std::cerr<<"TLS benchmark failed: "<<e.what()<<"\n";return 1;
    }
}

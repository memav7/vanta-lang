#define VANTA_EMBED_EXPORT
#include "embed.h"
#include "vvm.hpp"
#include "register_vm.hpp"
#include <optional>
#include <cmath>
#include <limits>
#include <memory>
#include <sstream>
#include <streambuf>
#include <string>
#include <vector>
#include <stdexcept>

struct vanta_program {
    const std::optional<vvm::PreparedProgram> program;
    const std::optional<vvm::register_vm::Prepared> registers;
    const vvm::Function signature;
    explicit vanta_program(vvm::PreparedProgram p):program(std::move(p)) {}
    vanta_program(vvm::register_vm::Prepared p,const vvm::Function& fn):
        registers(std::move(p)),signature{fn.name,fn.argc,0,fn.result,fn.params,{}} {}
    const vvm::Function* function(const std::string& name)const {
        return program?program->function(name):(signature.name==name?&signature:nullptr);
    }
};
struct vanta_result { vvm::HostValue value; std::string output; };

namespace {
constexpr std::size_t MaxArtifact=4u*1024u*1024u;
constexpr std::size_t MaxArgs=128u;
struct CappedOutput final : std::streambuf {
    std::string data;
    std::size_t max;
    explicit CappedOutput(std::size_t cap):max(cap) {}
    std::streamsize xsputn(const char* s,std::streamsize n) override {
        if(n<0 || static_cast<std::uint64_t>(n)>max-data.size()) return 0;
        data.append(s,static_cast<std::size_t>(n));
        return n;
    }
    int_type overflow(int_type c) override {
        if(traits_type::eq_int_type(c,traits_type::eof())) return traits_type::not_eof(c);
        if(data.size()==max) return traits_type::eof();
        data.push_back(traits_type::to_char_type(c));
        return c;
    }
};
bool range(std::uint64_t n,std::uint64_t hi){return n>=1 && n<=hi;}
bool limits_from(const vanta_limits* c,vvm::Limits& l) {
    if(!c)return true;
    if(c->struct_size!=sizeof(vanta_limits) || c->abi_version!=VANTA_EMBED_ABI_VERSION
        || !range(c->steps,100000000) || !range(c->allocation_bytes,256ull*1024*1024)
        || !range(c->output_bytes,1000000) || !range(c->frame_depth,128)
        || !range(c->stack_items,4096) || !range(c->list_items,100000)
        || !range(c->string_bytes,1000000))return false;
    l.steps=c->steps; l.allocation_bytes=static_cast<std::size_t>(c->allocation_bytes);
    l.output_bytes=static_cast<std::size_t>(c->output_bytes);
    l.frame_depth=static_cast<std::size_t>(c->frame_depth);
    l.stack_items=static_cast<std::size_t>(c->stack_items);
    l.list_items=static_cast<std::size_t>(c->list_items);
    l.string_bytes=static_cast<std::size_t>(c->string_bytes);
    return true;
}
bool identifier(const char* p,std::size_t n) {
    if(!p || !n || n>128)return false;
    auto alpha=[](char c){return (c>='a'&&c<='z')||(c>='A'&&c<='Z')||c=='_';};
    if(!alpha(p[0]))return false;
    for(std::size_t i=1;i<n;++i) if(!alpha(p[i])&&!(p[i]>='0'&&p[i]<='9')) return false;
    return true;
}
int kind(std::string_view type) {
    if(type=="Unit")return VANTA_UNIT;
    if(type=="Int")return VANTA_INT;
    if(type=="Float")return VANTA_FLOAT;
    if(type=="Bool")return VANTA_BOOL;
    if(type=="String")return VANTA_STRING;
    return -1;
}
bool arg_valid(const vanta_value& v,const vvm::Limits& l,std::size_t& bytes) {
    if(v.reserved || v.type>VANTA_STRING)return false;
    if(v.type!=VANTA_STRING && (v.text || v.text_len))return false;
    if(v.type!=VANTA_INT && v.type!=VANTA_BOOL && v.integer!=0)return false;
    if(v.type!=VANTA_FLOAT && v.number!=0.0)return false;
    if(v.type==VANTA_BOOL && !(v.integer==0 || v.integer==1))return false;
    if(v.type==VANTA_FLOAT && !std::isfinite(v.number))return false;
    if(v.type==VANTA_STRING) {
        if((v.text_len&&!v.text) || v.text_len>l.string_bytes ||
            v.text_len>l.allocation_bytes-bytes || v.text_len>MaxArtifact-bytes)return false;
        bytes+=v.text_len;
    }
    return true;
}
vvm::HostValue host_arg(const vanta_value& v) {
    using K=vvm::HostValue::Kind;
    vvm::HostValue r;
    switch(v.type) {
        case VANTA_UNIT:r.kind=K::Unit;break;
        case VANTA_INT:r.kind=K::Int;r.integer=v.integer;break;
        case VANTA_FLOAT:r.kind=K::Float;r.number=v.number;break;
        case VANTA_BOOL:r.kind=K::Bool;r.boolean=v.integer!=0;break;
        case VANTA_STRING:r.kind=K::String;
            if(v.text_len)r.text.assign(reinterpret_cast<const char*>(v.text),v.text_len);
            break;
        default:throw std::logic_error("invalid host argument");
    }
    return r;
}
}
extern "C" {
uint32_t vanta_abi_version(void){return VANTA_EMBED_ABI_VERSION;}
const char *vanta_status_message(vanta_status status) {
    switch(status) {
        case VANTA_OK:return "success";
        case VANTA_BAD_ARGUMENT:return "invalid embedding argument or limit";
        case VANTA_VERIFY_ERROR:return "bytecode rejected by verifier";
        case VANTA_RUNTIME_ERROR:return "execution rejected by native VM";
        case VANTA_UNSUPPORTED_TYPE:return "entrypoint type unsupported by scalar ABI";
        case VANTA_OUT_OF_MEMORY:return "embedding allocation failed";
        case VANTA_CANCELLED:return "execution cancelled or deadline exceeded";
        default:return "embedding internal error";
    }
}
vanta_status vanta_limits_default(vanta_limits *limits) {
    if(!limits)return VANTA_BAD_ARGUMENT;
    vvm::Limits l;
    *limits={sizeof(vanta_limits),VANTA_EMBED_ABI_VERSION,l.steps,l.allocation_bytes,
             1000000,l.frame_depth,l.stack_items,l.list_items,l.string_bytes};
    return VANTA_OK;
}
vanta_status vanta_program_load(const uint8_t *data,size_t data_len,vanta_program **out) {
    if(!out)return VANTA_BAD_ARGUMENT;
    *out=nullptr;
    if(!data || !data_len || data_len>MaxArtifact)return VANTA_BAD_ARGUMENT;
    try {
        std::istringstream stream(std::string(reinterpret_cast<const char*>(data),data_len));
        // Verify and decode once, before publishing the handle.
        auto handle=std::unique_ptr<vanta_program>(new vanta_program{vvm::load_prepared(stream)});
        *out=handle.release();
        return VANTA_OK;
    } catch(const vvm::Error&) {return VANTA_VERIFY_ERROR;}
      catch(const std::bad_alloc&) {return VANTA_OUT_OF_MEMORY;}
      catch(...) {return VANTA_INTERNAL_ERROR;}
}
vanta_status vanta_program_load_register(const uint8_t *data,size_t data_len,
    const char *name,size_t name_len,vanta_program **out) {
    if(!out)return VANTA_BAD_ARGUMENT;
    *out=nullptr;
    if(!data || !data_len || data_len>MaxArtifact || !identifier(name,name_len))return VANTA_BAD_ARGUMENT;
    try {
        const std::string fn(name,name_len);
        if(fn.rfind("__v8_",0)==0)return VANTA_BAD_ARGUMENT;
        std::istringstream stream(std::string(reinterpret_cast<const char*>(data),data_len));
        auto p=vvm::load(stream);
        const auto it=p.functions.find(fn);
        if(it==p.functions.end())return VANTA_BAD_ARGUMENT;
        auto scalar=[](std::string_view t){return t=="Int"||t=="Float"||t=="Bool"||t=="Unit"||t=="String";};
        if(!scalar(it->second.result))return VANTA_UNSUPPORTED_TYPE;
        for(const auto& t:it->second.params)if(!scalar(t))return VANTA_UNSUPPORTED_TYPE;
        // Lower and cache the selected transitive call graph. No fallback to
        // stack execution: an unsupported instruction prevents publication.
        auto handle=std::make_unique<vanta_program>(vvm::register_vm::Prepared::prepare(p,fn),it->second);
        *out=handle.release();
        return VANTA_OK;
    } catch(const vvm::Error&) {return VANTA_VERIFY_ERROR;}
      catch(const std::bad_alloc&) {return VANTA_OUT_OF_MEMORY;}
      catch(...) {return VANTA_INTERNAL_ERROR;}
}
void vanta_program_destroy(vanta_program *program) {delete program;}
static vanta_status invoke_impl(const vanta_program *program,const char *name,size_t name_len,
    const vanta_value *args,size_t argc,const vanta_limits *limits,uint64_t timeout_ms,vanta_result **out) {
    if(!out)return VANTA_BAD_ARGUMENT;
    *out=nullptr;
    if(!program || !identifier(name,name_len) || argc>MaxArgs || (argc&&!args))return VANTA_BAD_ARGUMENT;
    vvm::Limits lim;
    // Use the ABI default output bound even when the caller supplies NULL.
    lim.output_bytes=1000000;
    if(!limits_from(limits,lim))return VANTA_BAD_ARGUMENT;
    lim.timeout_ms=timeout_ms;
    try {
        const std::string fn(name,name_len);
        // Source lowerer reserves this namespace for generated/internal functions.
        // An erased nominal enum may otherwise look like a public Int argument.
        if(fn.rfind("__v8_",0)==0)return VANTA_BAD_ARGUMENT;
        const auto* i=program->function(fn);
        if(!i || argc!=i->params.size())return VANTA_BAD_ARGUMENT;
        if(kind(i->result)<0)return VANTA_UNSUPPORTED_TYPE;
        std::size_t bytes=0;
        for(std::size_t j=0;j<argc;++j) {
            int type=kind(i->params[j]);
            if(type<0)return VANTA_UNSUPPORTED_TYPE;
            if(args[j].type!=static_cast<uint32_t>(type)||!arg_valid(args[j],lim,bytes))return VANTA_BAD_ARGUMENT;
        }
        std::vector<vvm::HostValue> values;
        values.reserve(argc);
        for(std::size_t j=0;j<argc;++j) values.push_back(host_arg(args[j]));
        CappedOutput buffer(lim.output_bytes);
        std::ostream output(&buffer);
        auto result=std::make_unique<vanta_result>();
        result->value=program->registers?program->registers->invoke(values,output,lim):
            vvm::invoke(*program->program,fn,values,output,lim);
        if(!output)return VANTA_RUNTIME_ERROR;
        result->output=std::move(buffer.data);
        *out=result.release();
        return VANTA_OK;
    } catch(const vvm::Cancelled&) {return VANTA_CANCELLED;}
      catch(const vvm::Error&) {return VANTA_RUNTIME_ERROR;}
      catch(const std::bad_alloc&) {return VANTA_OUT_OF_MEMORY;}
      catch(...) {return VANTA_INTERNAL_ERROR;}
}
vanta_status vanta_program_invoke(const vanta_program *program,const char *name,size_t name_len,
    const vanta_value *args,size_t argc,const vanta_limits *limits,vanta_result **out) {
    return invoke_impl(program,name,name_len,args,argc,limits,0,out);
}
vanta_status vanta_program_invoke_timed(const vanta_program *program,const char *name,size_t name_len,
    const vanta_value *args,size_t argc,const vanta_limits *limits,uint64_t timeout_ms,vanta_result **out) {
    if(!out)return VANTA_BAD_ARGUMENT;
    *out=nullptr;
    if(!timeout_ms || timeout_ms>30000)return VANTA_BAD_ARGUMENT;
    return invoke_impl(program,name,name_len,args,argc,limits,timeout_ms,out);
}
vanta_status vanta_result_value(const vanta_result *result,vanta_value *out) {
    if(!out)return VANTA_BAD_ARGUMENT;
    *out={};
    if(!result)return VANTA_BAD_ARGUMENT;
    using K=vvm::HostValue::Kind;
    const auto& v=result->value;
    switch(v.kind) {
        case K::Unit:out->type=VANTA_UNIT;break;
        case K::Int:out->type=VANTA_INT;out->integer=v.integer;break;
        case K::Float:out->type=VANTA_FLOAT;out->number=v.number;break;
        case K::Bool:out->type=VANTA_BOOL;out->integer=v.boolean?1:0;break;
        case K::String:out->type=VANTA_STRING;
            out->text=reinterpret_cast<const uint8_t*>(v.text.data());out->text_len=v.text.size();break;
        default:return VANTA_INTERNAL_ERROR;
    }
    return VANTA_OK;
}
vanta_status vanta_result_output(const vanta_result *result,const uint8_t **data,size_t *len) {
    if(!data || !len)return VANTA_BAD_ARGUMENT;
    *data=nullptr;*len=0;
    if(!result)return VANTA_BAD_ARGUMENT;
    *data=reinterpret_cast<const uint8_t*>(result->output.data());*len=result->output.size();
    return VANTA_OK;
}
void vanta_result_destroy(vanta_result *result) {delete result;}
}

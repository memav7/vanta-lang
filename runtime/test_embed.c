/* Native C11 consumer independently checks the public scalar embedding ABI. */
#include "embed.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

int main(void) {
    static const char artifact[] =
        "VANTA-BC 2\n"
        "FUNC add 2 2 Int Int Int\n"
        "LOAD 0\nLOAD 1\nADD\nRET\nEND\n"
        "FUNC main 0 0 Unit\nPUSHU\nRET\nEND\nDONE\n";
    vanta_program *p = NULL;
    assert(vanta_abi_version()==VANTA_EMBED_ABI_VERSION);
    assert(vanta_program_load((const uint8_t *)artifact,sizeof(artifact)-1,&p)==VANTA_OK);
    assert(p!=NULL);
    vanta_limits l={0};
    assert(vanta_limits_default(&l)==VANTA_OK);
    assert(l.struct_size==sizeof(l));
    vanta_value a[2]={{0},{0}};
    a[0].type=VANTA_INT;a[0].integer=20;
    a[1].type=VANTA_INT;a[1].integer=22;
    vanta_result *r=NULL;
    assert(vanta_program_invoke(p,"add",3,a,2,&l,&r)==VANTA_OK);
    vanta_value value={0};
    assert(vanta_result_value(r,&value)==VANTA_OK);
    assert(value.type==VANTA_INT&&value.integer==42);
    const uint8_t *data=NULL;
    size_t len=123;
    assert(vanta_result_output(r,&data,&len)==VANTA_OK&&len==0);
    vanta_result_destroy(r);
    r=NULL;
    a[0].type=VANTA_BOOL;a[0].integer=1;
    assert(vanta_program_invoke(p,"add",3,a,2,NULL,&r)==VANTA_BAD_ARGUMENT&&r==NULL);
    assert(vanta_program_invoke(p,"main",4,NULL,0,NULL,&r)==VANTA_OK&&r!=NULL);
    /* Result owns copies, outlives program. */
    vanta_program_destroy(p);
    assert(vanta_result_value(r,&value)==VANTA_OK&&value.type==VANTA_UNIT);
    vanta_result_destroy(r);
    assert(vanta_program_load((const uint8_t *)"invalid",7,&p)==VANTA_VERIFY_ERROR&&p==NULL);
    assert(strcmp(vanta_status_message(VANTA_VERIFY_ERROR),"bytecode rejected by verifier")==0);
    puts("native C11 embedding ABI tests passed");
    return 0;
}

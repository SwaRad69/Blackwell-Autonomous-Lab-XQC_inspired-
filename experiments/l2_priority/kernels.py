"""PTX 7.4 kernels for serialized L2 retention measurements."""

BLOCK = 128
QUALIFIERS = ("first", "normal", "last", "unchanged", "default")


def make_ptx():
    """Emit ordinary load and per-thread async copy variants with equal footprints."""
    modules = [".version 7.4\n.target sm_80\n.address_size 64\n"]
    for path in ("ldg", "async"):
        for hint in QUALIFIERS:
            qualifier = ""
            operand = ""
            setup = ""
            if hint != "default":
                qualifier = ".L2::cache_hint"
                operand = ", %d6"
                setup = f"createpolicy.fractional.L2::evict_{hint}.b64 %d6, 0f3F800000;"

            shared = ""
            if path == "async":
                shared = f".shared .align 16 .b8 tile[{16 * BLOCK}];"
                setup += "\n    mov.u32 %r13, tile;\n    mad.lo.u32 %r13, %r0, 16, %r13;"
                read = f"""cp.async.cg.shared.global{qualifier} [%r13], [%d2], 16{operand};
    cp.async.wait_all;
    ld.shared.v4.u32 {{%r7, %r8, %r9, %r10}}, [%r13];"""
            else:
                read = f"ld.global.cg{qualifier}.v4.u32 {{%r7, %r8, %r9, %r10}}, [%d2]{operand};"

            modules.append(f"""
.visible .entry {path}_{hint}(
    .param .u64 input_ptr,
    .param .u64 output_ptr,
    .param .u32 vectors
)
{{
    .reg .pred %p;
    .reg .b32 %r<14>;
    .reg .b64 %d<7>;
    {shared}
    ld.param.u64 %d0, [input_ptr];
    ld.param.u64 %d1, [output_ptr];
    ld.param.u32 %r12, [vectors];
    mov.u32 %r0, %tid.x;
    mov.u32 %r1, %ctaid.x;
    mov.u32 %r2, %ntid.x;
    mov.u32 %r3, %nctaid.x;
    mad.lo.u32 %r4, %r1, %r2, %r0;
    mov.u32 %r5, %r4;
    mul.lo.u32 %r6, %r2, %r3;
    mov.u32 %r11, 0;
    {setup}
read_loop:
    setp.ge.u32 %p, %r5, %r12;
    @%p bra read_done;
    mul.wide.u32 %d2, %r5, 16;
    add.u64 %d2, %d0, %d2;
    {read}
    add.u32 %r7, %r7, %r8;
    add.u32 %r9, %r9, %r10;
    add.u32 %r11, %r11, %r7;
    add.u32 %r11, %r11, %r9;
    add.u32 %r5, %r5, %r6;
    bra read_loop;
read_done:
    mul.wide.u32 %d4, %r4, 4;
    add.u64 %d4, %d1, %d4;
    st.global.u32 [%d4], %r11;
    ret;
}}
""")
    modules.append("""
.visible .entry chase(
    .param .u64 hot_ptr,
    .param .u64 result_ptr,
    .param .u32 records,
    .param .u32 steps,
    .param .u32 start_index
)
{
    .reg .pred %p;
    .reg .b32 %r<7>;
    .reg .b64 %d<8>;
    ld.param.u64 %d0, [hot_ptr];
    ld.param.u64 %d1, [result_ptr];
    ld.param.u32 %r0, [records];
    ld.param.u32 %r1, [steps];
    ld.param.u32 %r2, [start_index];
    mov.u32 %r4, %smid;
    mov.u64 %d3, %globaltimer;
    mov.u64 %d2, %clock64;
    setp.eq.u64 %p, %d2, 0;
    @%p bra invalid_probe;
    mov.u32 %r3, 0;
chase_loop:
    setp.ge.u32 %p, %r2, %r0;
    @%p bra invalid_probe;
    mul.wide.u32 %d4, %r2, 128;
    add.u64 %d4, %d0, %d4;
    ld.global.cg.u32 %r2, [%d4];
    add.u32 %r3, %r3, 1;
    setp.lt.u32 %p, %r3, %r1;
    @%p bra chase_loop;
    // The final load result feeds the branch before both timer reads.
    setp.ge.u32 %p, %r2, %r0;
    @%p bra invalid_probe;
    mov.u64 %d5, %clock64;
    mov.u64 %d6, %globaltimer;
    sub.u64 %d5, %d5, %d2;
    sub.u64 %d6, %d6, %d3;
    st.global.u64 [%d1], %d5;
    st.global.u64 [%d1+8], %d6;
    st.global.u32 [%d1+16], %r2;
    st.global.u32 [%d1+20], %r4;
    ret;
invalid_probe:
    mov.u64 %d7, 0;
    mov.u32 %r6, 0xffffffff;
    st.global.u64 [%d1], %d7;
    st.global.u64 [%d1+8], %d7;
    st.global.u32 [%d1+16], %r6;
    st.global.u32 [%d1+20], %r4;
    ret;
}
""")
    return "\n".join(modules)

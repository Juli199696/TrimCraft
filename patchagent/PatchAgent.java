import java.io.File;
import java.lang.instrument.Instrumentation;
import java.security.ProtectionDomain;
import java.util.ArrayList;
import java.util.List;

public class PatchAgent {
    public static void premain(String args, Instrumentation inst) {
        try {
            java.net.URL loc = PatchAgent.class.getProtectionDomain()
                    .getCodeSource().getLocation();
            inst.appendToSystemClassLoaderSearch(
                    new java.util.jar.JarFile(new File(loc.toURI())));
        } catch (Exception e) {
            System.err.println("PATCHLOG agent cp append failed: " + e);
        }
        inst.addTransformer(new Xform(), false);
        System.err.println("PATCHLOG agent installed");
    }

    static class Xform implements java.lang.instrument.ClassFileTransformer {
        public byte[] transform(ClassLoader loader, String className,
                                Class<?> classBeingRedefined,
                                ProtectionDomain pd, byte[] buf) {
            if (!"com/mojang/renderpearl/backend/opengl/GlCommandEncoder"
                    .equals(className)) {
                return null;
            }
            try {
                org.objectweb.asm.ClassReader cr =
                        new org.objectweb.asm.ClassReader(buf);
                org.objectweb.asm.ClassWriter cw =
                        new org.objectweb.asm.ClassWriter(
                                cr, org.objectweb.asm.ClassWriter.COMPUTE_FRAMES
                                        | org.objectweb.asm.ClassWriter.COMPUTE_MAXS);
                org.objectweb.asm.ClassVisitor cv =
                        new org.objectweb.asm.ClassVisitor(
                                org.objectweb.asm.Opcodes.ASM9, cw) {
                    public org.objectweb.asm.MethodVisitor visitMethod(
                            int acc, String name, String desc, String sig,
                            String[] ex) {
                        org.objectweb.asm.MethodVisitor mv =
                                super.visitMethod(acc, name, desc, sig, ex);
                        if (!name.equals("copyBufferToTexture")
                                || !desc.contains("GpuBufferSlice")) {
                            return mv;
                        }
                        return new Buffering(mv);
                    }
                };
                cr.accept(cv, org.objectweb.asm.ClassReader.SKIP_DEBUG);
                System.err.println("PATCHLOG transformed GlCommandEncoder");
                return cw.toByteArray();
            } catch (Throwable t) {
                System.err.println("PATCHLOG transform failed: " + t);
                return null;
            }
        }
    }

    /** Buffers one method, injects PatchLog.log at entry, and rewrites
     *  the LAST IFEQ (the glGetError==0 check) to GOTO (suppress throw). */
    static class Buffering extends org.objectweb.asm.MethodVisitor {
        final List<Object[]> insns = new ArrayList<>();
        final List<Object[]> tryCatch = new ArrayList<>();
        int maxStack, maxLocals;

        Buffering(org.objectweb.asm.MethodVisitor mv) {
            super(org.objectweb.asm.Opcodes.ASM9, mv);
        }

        public void visitCode() { insns.add(new Object[]{"code"}); }
        public void visitFrame(int t, int n, Object[] l, int m, Object[] s) {
            insns.add(new Object[]{"frame", t, n, l, m, s});
        }
        public void visitInsn(int op) { insns.add(new Object[]{"insn", op}); }
        public void visitIntInsn(int op, int v) { insns.add(new Object[]{"int", op, v}); }
        public void visitVarInsn(int op, int v) { insns.add(new Object[]{"var", op, v}); }
        public void visitTypeInsn(int op, String t) { insns.add(new Object[]{"type", op, t}); }
        public void visitFieldInsn(int op, String o, String n, String d) {
            insns.add(new Object[]{"field", op, o, n, d});
        }
        public void visitMethodInsn(int op, String o, String n, String d, boolean itf) {
            insns.add(new Object[]{"method", op, o, n, d, itf});
        }
        public void visitInvokeDynamicInsn(String n, String d,
                org.objectweb.asm.Handle h, Object... a) {
            insns.add(new Object[]{"indy", n, d, h, a});
        }
        public void visitJumpInsn(int op, org.objectweb.asm.Label l) {
            insns.add(new Object[]{"jump", op, l});
        }
        public void visitLabel(org.objectweb.asm.Label l) {
            insns.add(new Object[]{"label", l});
        }
        public void visitLdcInsn(Object v) { insns.add(new Object[]{"ldc", v}); }
        public void visitIincInsn(int v, int i) { insns.add(new Object[]{"iinc", v, i}); }
        public void visitTableSwitchInsn(int min, int max,
                org.objectweb.asm.Label dflt, org.objectweb.asm.Label[] labels) {
            insns.add(new Object[]{"tswitch", min, max, dflt, labels});
        }
        public void visitLookupSwitchInsn(org.objectweb.asm.Label dflt,
                int[] keys, org.objectweb.asm.Label[] labels) {
            insns.add(new Object[]{"lswitch", dflt, keys, labels});
        }
        public void visitMultiANewArrayInsn(String d, int dims) {
            insns.add(new Object[]{"multi", d, dims});
        }
        public void visitTryCatchBlock(org.objectweb.asm.Label s,
                org.objectweb.asm.Label e, org.objectweb.asm.Label h, String t) {
            tryCatch.add(new Object[]{s, e, h, t});
        }
        public void visitMaxs(int ms, int ml) { maxStack = ms; maxLocals = ml; }

        public void visitEnd() {
            // Fix Mojang GlCommandEncoder bug: PixelStorei(SKIP_ROWS=32878)
            // is loaded with slot5 (srcHeight) instead of 0. The PBO offset
            // already encodes srcX/srcY, so SKIP_ROWS must be 0; on strict
            // GLES drivers (PowerVR via Core4ES) srcHeight skips past the
            // end of the buffer -> GL_INVALID_VALUE (1281).
            for (int i = 0; i + 2 < insns.size(); i++) {
                Object[] a = insns.get(i), b = insns.get(i + 1),
                        c = insns.get(i + 2);
                if ("ldc".equals(a[0]) && Integer.valueOf(32878).equals(a[1])
                        && "var".equals(b[0])
                        && (Integer) b[1] == org.objectweb.asm.Opcodes.ILOAD
                        && (Integer) b[2] == 5
                        && "method".equals(c[0])
                        && "glPixelStorei".equals(c[3])) {
                    insns.set(i + 1, new Object[]{"insn",
                            org.objectweb.asm.Opcodes.ICONST_0});
                    System.err.println("PATCHLOG fixed SKIP_ROWS arg -> 0");
                    break;
                }
            }
            int last = -1;
            for (int i = insns.size() - 1; i >= 0; i--) {
                Object[] in = insns.get(i);
                if ("jump".equals(in[0])
                        && (Integer) in[1] == org.objectweb.asm.Opcodes.IFEQ) {
                    last = i;
                    break;
                }
            }
            mv.visitCode();
            for (Object[] tc : tryCatch) {
                mv.visitTryCatchBlock((org.objectweb.asm.Label) tc[0],
                        (org.objectweb.asm.Label) tc[1],
                        (org.objectweb.asm.Label) tc[2], (String) tc[3]);
            }
            // entry injection: PatchLog.log(slice, 2,3,4,5, tex, 7,8,9,10,11,12)
            mv.visitVarInsn(org.objectweb.asm.Opcodes.ALOAD, 1);
            mv.visitVarInsn(org.objectweb.asm.Opcodes.ILOAD, 2);
            mv.visitVarInsn(org.objectweb.asm.Opcodes.ILOAD, 3);
            mv.visitVarInsn(org.objectweb.asm.Opcodes.ILOAD, 4);
            mv.visitVarInsn(org.objectweb.asm.Opcodes.ILOAD, 5);
            mv.visitVarInsn(org.objectweb.asm.Opcodes.ALOAD, 6);
            mv.visitVarInsn(org.objectweb.asm.Opcodes.ILOAD, 7);
            mv.visitVarInsn(org.objectweb.asm.Opcodes.ILOAD, 8);
            mv.visitVarInsn(org.objectweb.asm.Opcodes.ILOAD, 9);
            mv.visitVarInsn(org.objectweb.asm.Opcodes.ILOAD, 10);
            mv.visitVarInsn(org.objectweb.asm.Opcodes.ILOAD, 11);
            mv.visitVarInsn(org.objectweb.asm.Opcodes.ILOAD, 12);
            mv.visitMethodInsn(org.objectweb.asm.Opcodes.INVOKESTATIC,
                    "PatchLog", "log",
                    "(Ljava/lang/Object;IIIILjava/lang/Object;IIIIII)V", false);
            for (int i = 0; i < insns.size(); i++) {
                Object[] in = insns.get(i);
                String k = (String) in[0];
                switch (k) {
                    case "code": break; // already emitted above
                    case "frame": mv.visitFrame((Integer) in[1], (Integer) in[2],
                            (Object[]) in[3], (Integer) in[4], (Object[]) in[5]); break;
                    case "insn": mv.visitInsn((Integer) in[1]); break;
                    case "int": mv.visitIntInsn((Integer) in[1], (Integer) in[2]); break;
                    case "var": mv.visitVarInsn((Integer) in[1], (Integer) in[2]); break;
                    case "type": mv.visitTypeInsn((Integer) in[1], (String) in[2]); break;
                    case "field": mv.visitFieldInsn((Integer) in[1], (String) in[2],
                            (String) in[3], (String) in[4]); break;
                    case "method": mv.visitMethodInsn((Integer) in[1], (String) in[2],
                            (String) in[3], (String) in[4], (Boolean) in[5]); break;
                    case "indy": mv.visitInvokeDynamicInsn((String) in[1],
                            (String) in[2], (org.objectweb.asm.Handle) in[3],
                            (Object[]) in[4]); break;
                    case "jump": {
                        int op = (Integer) in[1];
                        if (i == last) op = org.objectweb.asm.Opcodes.GOTO;
                        mv.visitJumpInsn(op, (org.objectweb.asm.Label) in[2]);
                        break;
                    }
                    case "label": mv.visitLabel((org.objectweb.asm.Label) in[1]); break;
                    case "ldc": mv.visitLdcInsn(in[1]); break;
                    case "iinc": mv.visitIincInsn((Integer) in[1], (Integer) in[2]); break;
                    case "tswitch": mv.visitTableSwitchInsn((Integer) in[1],
                            (Integer) in[2], (org.objectweb.asm.Label) in[3],
                            (org.objectweb.asm.Label[]) in[4]); break;
                    case "lswitch": mv.visitLookupSwitchInsn(
                            (org.objectweb.asm.Label) in[1], (int[]) in[2],
                            (org.objectweb.asm.Label[]) in[3]); break;
                    case "multi": mv.visitMultiANewArrayInsn((String) in[1],
                            (Integer) in[2]); break;
                    default: break;
                }
            }
            mv.visitMaxs(maxStack, maxLocals);
            mv.visitEnd();
        }
    }
}

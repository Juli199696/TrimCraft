import java.lang.instrument.ClassFileTransformer;
import java.lang.instrument.Instrumentation;
import java.security.ProtectionDomain;
import org.objectweb.asm.ClassReader;
import org.objectweb.asm.ClassVisitor;
import org.objectweb.asm.ClassWriter;
import org.objectweb.asm.MethodVisitor;
import org.objectweb.asm.Opcodes;

/** Synchronize RenderPearl's cached binding with Core4ES before 2D uploads. */
public final class PatchAgent implements ClassFileTransformer {
    private static final String GL = "org/lwjgl/opengl/GL33C";
    private static final String BACKEND = "com/mojang/renderpearl/backend/opengl/";

    public static void premain(String args, Instrumentation instrumentation) {
        instrumentation.addTransformer(new PatchAgent());
    }

    @Override
    public byte[] transform(ClassLoader loader, String name, Class<?> type,
                            ProtectionDomain domain, byte[] original) {
        if (!(BACKEND + "GlCommandEncoder").equals(name)) return null;
        ClassReader reader = new ClassReader(original);
        ClassWriter writer = new ClassWriter(reader, ClassWriter.COMPUTE_MAXS);
        class Encoder extends ClassVisitor {
            int bindings;

            Encoder() {
                super(Opcodes.ASM9, writer);
            }

            @Override
            public MethodVisitor visitMethod(int access, String method, String descriptor,
                                             String signature, String[] exceptions) {
                MethodVisitor out = super.visitMethod(access, method, descriptor, signature, exceptions);
                if (!method.equals("copyBufferToTexture") && !method.equals("writeToTexture")) return out;
                return new MethodVisitor(Opcodes.ASM9, out) {
                    @Override
                    public void visitMethodInsn(int opcode, String owner, String call,
                                                String desc, boolean isInterface) {
                        if (opcode == Opcodes.INVOKEVIRTUAL && owner.equals(BACKEND + "GlStateManager")
                                && call.equals("_bindTexture") && desc.equals("(I)V")) {
                            // Keep the game cache accurate, then bind even on a cache hit.
                            super.visitInsn(Opcodes.DUP_X1);
                            super.visitMethodInsn(opcode, owner, call, desc, isInterface);
                            super.visitIntInsn(Opcodes.SIPUSH, 3553); // GL_TEXTURE_2D
                            super.visitInsn(Opcodes.SWAP);
                            super.visitMethodInsn(Opcodes.INVOKESTATIC, GL, "glBindTexture", "(II)V", false);
                            bindings++;
                            return;
                        }
                        super.visitMethodInsn(opcode, owner, call, desc, isInterface);
                    }
                };
            }
        }
        Encoder encoder = new Encoder();
        reader.accept(encoder, 0);
        if (encoder.bindings != 2) return null;
        System.err.println("TrimCraft: enabled explicit 2D upload bindings");
        return writer.toByteArray();
    }
}

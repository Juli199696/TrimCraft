import java.lang.instrument.ClassFileTransformer;
import java.lang.instrument.Instrumentation;
import java.security.ProtectionDomain;
import org.objectweb.asm.*;

public final class PatchAgent implements ClassFileTransformer {
    private static final String ENCODER =
        "com/mojang/renderpearl/backend/opengl/GlCommandEncoder";

    public static void premain(String args, Instrumentation inst) {
        inst.addTransformer(new PatchAgent());
    }

    @Override
    public byte[] transform(ClassLoader loader, String name, Class<?> type,
                            ProtectionDomain domain, byte[] bytes) {
        if (!ENCODER.equals(name)) return null;
        ClassReader reader = new ClassReader(bytes);
        ClassWriter writer = new ClassWriter(reader, ClassWriter.COMPUTE_MAXS);
        class EncoderVisitor extends ClassVisitor {
            int matches;

            EncoderVisitor() {
                super(Opcodes.ASM9, writer);
            }

            @Override
            public MethodVisitor visitMethod(int access, String method, String descriptor,
                                             String signature, String[] exceptions) {
                MethodVisitor visitor = super.visitMethod(access, method, descriptor, signature, exceptions);
                if (!method.equals("copyBufferToTexture") ||
                    !descriptor.equals("(Lcom/mojang/renderpearl/api/buffers/GpuBufferSlice;IIII" +
                                       "Lcom/mojang/renderpearl/api/textures/GpuTexture;IIIIII)V")) {
                    return visitor;
                }
                return new MethodVisitor(Opcodes.ASM9, visitor) {
                    @Override
                    public void visitMethodInsn(int opcode, String owner, String call,
                                                String desc, boolean isInterface) {
                        if (opcode == Opcodes.INVOKESTATIC && owner.equals("org/lwjgl/opengl/GL33C")
                                && call.equals("glTexSubImage2D") && desc.equals("(IIIIIIIIJ)V")) {
                            // Source width and format.blockSize() in the 26.4.1 encoder.
                            super.visitVarInsn(Opcodes.ILOAD, 4);
                            super.visitVarInsn(Opcodes.ILOAD, 14);
                            super.visitMethodInsn(opcode, "TrimCraftUpload", "upload",
                                                  "(IIIIIIIIJII)V", false);
                            matches++;
                        } else {
                            super.visitMethodInsn(opcode, owner, call, desc, isInterface);
                        }
                    }
                };
            }
        }
        EncoderVisitor visitor = new EncoderVisitor();
        reader.accept(visitor, 0);
        return visitor.matches == 1 ? writer.toByteArray() : null;
    }
}

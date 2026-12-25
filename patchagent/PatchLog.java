/** Helper loaded by the transformed GlCommandEncoder (system CP). */
public class PatchLog {
    public static void log(Object slice, int a2, int a3, int a4, int a5,
                           Object tex, int a7, int a8, int a9, int a10,
                           int a11, int a12) {
        if (!"1".equals(System.getProperty("patchlog"))) {
            return; // logging off by default (agent fixes still apply)
        }
        if (a9 > 64 || a10 > 64) {
            return; // only small uploads (font glyphs) are interesting
        }
        try {
            Object fmt = tex.getClass().getMethod("getFormat").invoke(tex);
            Object label = tex.getClass().getMethod("getLabel").invoke(tex);
            Object w = tex.getClass().getMethod("getWidth", int.class).invoke(tex, 0);
            Object h = tex.getClass().getMethod("getHeight", int.class).invoke(tex, 0);
            Object mips = tex.getClass().getMethod("getMipLevels").invoke(tex);
            Object usage = tex.getClass().getMethod("usage").invoke(tex);
            Object off = slice.getClass().getMethod("offset").invoke(slice);
            Object len = slice.getClass().getMethod("length").invoke(slice);
            System.err.println("PATCHLOG copyBufferToTexture sliceOffset="
                    + off + " sliceLen=" + len
                    + " srcX=" + a2 + " srcY=" + a3 + " srcW=" + a4
                    + " srcH=" + a5 + " dstX=" + a7 + " dstY=" + a8
                    + " w=" + a9 + " h=" + a10 + " level=" + a11
                    + " layer=" + a12 + " texLabel=" + label
                    + " texFormat=" + fmt + " texSize=" + w + "x" + h
                    + " mips=" + mips + " usage=" + usage);
        } catch (Throwable t) {
            System.err.println("PATCHLOG failed: " + t);
        }
    }
}


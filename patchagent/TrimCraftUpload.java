import java.nio.ByteBuffer;
import static org.lwjgl.opengl.GL33C.*;

/** Render-thread only. Keep atlas stride out of the GLES subimage path. */
public final class TrimCraftUpload {
    private static ByteBuffer scratch;

    public static void upload(int target, int level, int x, int y, int width, int height,
                              int format, int type, long offset, int sourceWidth, int texelSize) {
        // Full-width transfers already have contiguous rows.
        if (width <= 0 || height <= 0 || sourceWidth <= width || texelSize <= 0) {
            glTexSubImage2D(target, level, x, y, width, height, format, type, offset);
            return;
        }
        int stride = Math.multiplyExact(sourceWidth, texelSize);
        int rowBytes = Math.multiplyExact(width, texelSize);
        int size = Math.multiplyExact(height, rowBytes);
        long span = (long) (height - 1) * stride + rowBytes;
        int buffer = glGetInteger(GL_PIXEL_UNPACK_BUFFER_BINDING);
        if (buffer == 0 || span > Integer.MAX_VALUE || size > 1024 * 1024) {
            glTexSubImage2D(target, level, x, y, width, height, format, type, offset);
            return;
        }
        if (scratch == null || scratch.capacity() < size) {
            scratch = ByteBuffer.allocateDirect(Math.max(4096, size));
        }
        ByteBuffer source = glMapBufferRange(GL_PIXEL_UNPACK_BUFFER, offset, span, GL_MAP_READ_BIT);
        if (source == null) throw new IllegalStateException("Cannot map font upload buffer");
        try {
            scratch.clear();
            for (int row = 0; row < height; row++) {
                source.limit(row * stride + rowBytes).position(row * stride);
                scratch.put(source);
            }
            scratch.flip();
        } finally {
            if (!glUnmapBuffer(GL_PIXEL_UNPACK_BUFFER)) {
                throw new IllegalStateException("Font upload buffer lost");
            }
        }
        glBindBuffer(GL_PIXEL_UNPACK_BUFFER, 0);
        glPixelStorei(GL_UNPACK_ALIGNMENT, 1);
        glPixelStorei(GL_UNPACK_ROW_LENGTH, 0);
        glPixelStorei(GL_UNPACK_IMAGE_HEIGHT, 0);
        try {
            glTexSubImage2D(target, level, x, y, width, height, format, type, scratch);
        } finally {
            glBindBuffer(GL_PIXEL_UNPACK_BUFFER, buffer);
            glPixelStorei(GL_UNPACK_ALIGNMENT, 4);
        }
    }
}

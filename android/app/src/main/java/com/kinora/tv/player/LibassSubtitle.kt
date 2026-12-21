package com.kinora.tv.player

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Rect
import android.util.Log
import android.view.View
import androidx.core.graphics.createBitmap
import io.github.peerless2012.ass.Ass
import io.github.peerless2012.ass.AssRender
import io.github.peerless2012.ass.AssTexType
import io.github.peerless2012.ass.AssTrack
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.sqrt

/** A styled track that renders whole pictures on a thread of its own, see [LibassTrack]. */
interface StyledTrack {
    /** True once rendering failed for good, so the track draws from its fallback cues. */
    val failed: Boolean

    /** Sets the size of the subtitle area in pixels and the video's own size, which the renderer scales by. */
    fun setSizes(areaWidth: Int, areaHeight: Int, videoWidth: Int, videoHeight: Int)

    /**
     * Renders the subtitle at timeMs of the file's clock and calls onReady on the render thread
     * when the picture changed or rendering failed. Returns false while the previous frame is
     * still rendering.
     */
    fun requestFrame(timeMs: Long, onReady: () -> Unit): Boolean

    /** The picture to draw now, null when no subtitle shows. Marks it as on screen. */
    fun currentPicture(): Bitmap?

    fun release()
}

/**
 * One ASS track in libass, with the file's fonts. Frames render on a thread of their own and
 * are composed into one picture the size of the subtitle area, which [AssOverlayView] draws
 * over the video. Three pictures take turns, so the one on screen is never written while it
 * shows. When libass fails while rendering, [failed] turns true and the player draws the
 * track with Media3's SSA parser instead.
 */
class LibassTrack private constructor(private val ass: Ass, private val track: AssTrack, private val render: AssRender) : StyledTrack {
    private val thread: ExecutorService = Executors.newSingleThreadExecutor { task ->
        Thread(task, "kinora-libass").apply { isDaemon = true }
    }
    private val busy = AtomicBoolean(false)
    private val released = AtomicBoolean(false)
    private val lock = Any()
    private val buffers = arrayOfNulls<Bitmap>(BUFFER_COUNT)
    private val paint = Paint(Paint.FILTER_BITMAP_FLAG)

    // Set on the render thread under lock, read by the view under lock.
    private var latest: Bitmap? = null
    private var shown: Bitmap? = null

    // Wanted sizes from the view, applied on the render thread before the next frame.
    @Volatile private var wantedFrame = 0 to 0

    @Volatile private var wantedStorage = 0 to 0
    private var appliedFrame = 0 to 0
    private var appliedStorage = 0 to 0

    @Volatile
    override var failed = false
        private set

    override fun setSizes(areaWidth: Int, areaHeight: Int, videoWidth: Int, videoHeight: Int) {
        wantedFrame = renderSize(areaWidth, areaHeight)
        wantedStorage = videoWidth to videoHeight
    }

    override fun requestFrame(timeMs: Long, onReady: () -> Unit): Boolean {
        if (failed || released.get() || !busy.compareAndSet(false, true)) return false
        thread.execute {
            try {
                if (renderFrame(timeMs)) onReady()
            } catch (error: Throwable) {
                if (error is VirtualMachineError) throw error
                Log.w(TAG, "libass could not render a frame", error)
                failed = true
                onReady()
            } finally {
                busy.set(false)
            }
        }
        return true
    }

    override fun currentPicture(): Bitmap? = synchronized(lock) {
        shown = latest
        latest
    }

    private fun renderFrame(timeMs: Long): Boolean {
        if (released.get()) return false
        val frameSize = wantedFrame
        val storage = wantedStorage
        if (frameSize.first <= 0 || frameSize.second <= 0) return false
        val resized = frameSize != appliedFrame
        if (resized) {
            render.setFrameSize(frameSize.first, frameSize.second)
            appliedFrame = frameSize
        }
        if (storage != appliedStorage && storage.first > 0 && storage.second > 0) {
            render.setStorageSize(storage.first, storage.second)
            appliedStorage = storage
        }
        render.setTrack(track)
        val frame = render.renderFrame(timeMs, AssTexType.BITMAP_ALPHA)
        if (frame == null) return publish(null)
        if (frame.changed == 0 && !resized) return false
        val images = frame.images ?: return publish(null)
        val target = freeBuffer(frameSize.first, frameSize.second)
        target.eraseColor(0)
        val canvas = Canvas(target)
        for (image in images) {
            val bitmap = image.bitmap ?: continue
            paint.color = argbOf(image.color)
            canvas.drawBitmap(bitmap, image.x.toFloat(), image.y.toFloat(), paint)
            bitmap.recycle()
        }
        return publish(target)
    }

    private fun publish(picture: Bitmap?): Boolean = synchronized(lock) {
        if (latest == null && picture == null) return false
        latest = picture
        true
    }

    /** A picture that is neither on screen nor waiting to be shown, made again when the size changed. */
    private fun freeBuffer(width: Int, height: Int): Bitmap = synchronized(lock) {
        val slot = buffers.indices.first { buffers[it] == null || (buffers[it] !== shown && buffers[it] !== latest) }
        val existing = buffers[slot]
        if (existing != null && existing.width == width && existing.height == height) return existing
        createBitmap(width, height).also { buffers[slot] = it }
    }

    override fun release() {
        if (!released.compareAndSet(false, true)) return
        thread.execute {
            render.release()
            track.release()
            ass.release()
            synchronized(lock) {
                latest = null
                buffers.fill(null)
            }
        }
        thread.shutdown()
    }

    companion object {
        private const val TAG = "KinoraLibass"
        private const val BUFFER_COUNT = 3

        /** The largest subtitle picture libass draws. Larger areas render at this size and are scaled up. */
        private const val MAX_RENDER_PIXELS = 1920 * 1080

        /**
         * Loads an ASS file with its fonts. Returns null when libass cannot load on this device
         * or finds no events, so the caller uses Media3's parser instead.
         */
        fun open(file: ByteArray, fonts: List<Pair<String, ByteArray>>): LibassTrack? {
            var ass: Ass? = null
            return try {
                val library = Ass().also { ass = it }
                fonts.forEach { (name, data) -> library.addFont(name, data) }
                val track = library.createTrack()
                val body = withoutByteOrderMark(file)
                track.readBuffer(body, 0, body.size)
                if (track.getEvents().isNullOrEmpty()) {
                    track.release()
                    library.release()
                    return null
                }
                LibassTrack(library, track, library.createRender())
            } catch (error: LinkageError) {
                Log.w(TAG, "libass is not available on this device", error)
                ass?.release()
                null
            } catch (error: RuntimeException) {
                Log.w(TAG, "libass could not load the subtitle", error)
                ass?.release()
                null
            }
        }

        /** libass reads the section names from the first bytes, so a UTF-8 byte order mark is left out. */
        fun withoutByteOrderMark(file: ByteArray): ByteArray {
            val marked = file.size >= 3 && file[0] == 0xEF.toByte() && file[1] == 0xBB.toByte() && file[2] == 0xBF.toByte()
            return if (marked) file.copyOfRange(3, file.size) else file
        }

        /** libass colors are RGBA with the alpha counting transparency. Android wants opacity first. */
        fun argbOf(rgba: Int): Int {
            val red = rgba ushr 24 and 0xFF
            val green = rgba ushr 16 and 0xFF
            val blue = rgba ushr 8 and 0xFF
            val alpha = 0xFF - (rgba and 0xFF)
            return (alpha shl 24) or (red shl 16) or (green shl 8) or blue
        }

        /** The area's size scaled down to the render limit, kept even, with its aspect ratio. */
        fun renderSize(width: Int, height: Int): Pair<Int, Int> {
            if (width <= 0 || height <= 0) return 0 to 0
            val pixels = width.toLong() * height
            if (pixels <= MAX_RENDER_PIXELS) return width to height
            val scale = sqrt(MAX_RENDER_PIXELS.toDouble() / pixels)
            return ((width * scale).toInt() and 1.inv()).coerceAtLeast(2) to ((height * scale).toInt() and 1.inv()).coerceAtLeast(2)
        }
    }
}

/** Draws the pictures of a [StyledTrack] over the video, scaled to the view. */
class AssOverlayView(context: Context) : View(context) {
    private val paint = Paint(Paint.FILTER_BITMAP_FLAG)
    private val destination = Rect()

    var track: StyledTrack? = null
        set(value) {
            field = value
            invalidate()
        }

    init {
        setWillNotDraw(false)
    }

    override fun onDraw(canvas: Canvas) {
        val picture = track?.currentPicture() ?: return
        destination.set(0, 0, width, height)
        canvas.drawBitmap(picture, null, destination, paint)
    }
}

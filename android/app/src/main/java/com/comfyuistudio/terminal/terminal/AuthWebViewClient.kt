package com.comfyuistudio.terminal.terminal

import android.graphics.Bitmap
import android.net.http.SslError
import android.os.Handler
import android.os.Looper
import android.webkit.RenderProcessGoneDetail
import android.webkit.SslErrorHandler
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient

/** Handles main-frame failures and keeps Chromium's error document off screen. */
class AuthWebViewClient(
    private val onConnectionError: () -> Unit,
    private val onLoadStarted: (String?) -> Unit,
) : WebViewClient() {
    private val handler = Handler(Looper.getMainLooper())
    private var currentUrl: String? = null
    private var failed = false
    private var released = false
    private var timeout: Runnable? = null

    fun load(view: WebView, url: String) {
        beginLoad(view, url)
        view.loadUrl(url)
    }

    private fun beginLoad(view: WebView, url: String?) {
        currentUrl = url
        view.alpha = 0f
        cancelTimeout()
        val pending = Runnable { fail(view) }
        timeout = pending
        handler.postDelayed(pending, 15_000L)
    }

    private fun fail(view: WebView, hide: Boolean = true) {
        if (failed || released) return
        failed = true
        cancelTimeout()
        if (hide) view.alpha = 0f
        onConnectionError()
    }

    fun release() {
        released = true
        cancelTimeout()
    }

    private fun cancelTimeout() {
        timeout?.let(handler::removeCallbacks)
        timeout = null
    }

    override fun onPageStarted(view: WebView, url: String?, favicon: Bitmap?) {
        if (failed || released) return
        if (url == null || url.startsWith("chrome-error:") || url.startsWith("about:neterror")) {
            fail(view)
            return
        }
        beginLoad(view, url)
        onLoadStarted(url)
    }

    override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
        if (request.isForMainFrame) fail(view)
    }

    override fun onReceivedHttpError(
        view: WebView, request: WebResourceRequest, errorResponse: WebResourceResponse,
    ) {
        if (request.isForMainFrame && errorResponse.statusCode in 502..504) fail(view)
    }

    override fun onReceivedSslError(view: WebView, handler: SslErrorHandler, error: SslError) {
        handler.cancel()
        if (error.url == currentUrl) fail(view)
    }

    override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
        fail(view, hide = false)
        return true
    }

    override fun onPageFinished(view: WebView, url: String?) {
        // Chromium also calls this after onReceivedError for its error document.
        if (failed || released || url == null || url != currentUrl) return
        cancelTimeout()
        view.alpha = 1f
    }
}

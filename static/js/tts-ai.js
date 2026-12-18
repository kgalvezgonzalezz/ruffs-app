// static/js/tts-ai.js
// AI Text-to-Speech Module — supports server TTS and browser Web Speech API

// RUFFS: voces como la de Google en Android leen las palabras en MAYÚSCULAS
// letra a letra («R, U, F, F, S»). El nombre de RUFFS y la palabra de
// activación (sea cual sea) se pasan a «Ruffs» antes de hablar.
export function speakableNames(text, extra) {
    if (!text) return text;
    const names = ['RUFFS'];
    if (extra && String(extra).trim().toLowerCase() !== 'ruffs') names.push(String(extra).trim());
    for (const name of names) {
        if (name.length < 2) continue;
        const esc = name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/\s+/g, '\\s+');
        const nice = name.split(/\s+/).map(w => w.charAt(0).toUpperCase() + w.slice(1).toLowerCase()).join(' ');
        text = text.replace(new RegExp('(^|[^\\p{L}\\p{N}])' + esc + '(?=$|[^\\p{L}\\p{N}])', 'giu'),
            (m, pre) => pre + nice);
    }
    return text;
}
window.ruffsSpeakable = (text, extra) => speakableNames(text,
    extra || (window.aiTTSManager && window.aiTTSManager.wakeWord) || '');

class AITTSManager {
    constructor() {
        this.currentAudio = null;
        this.isPlaying = false;
        this.available = false;
        this.useBrowserTTS = false;
        this.browserVoice = '';
        this.playbackSpeed = 1;
        this._provider = 'disabled';
        this.autoPlay = false;
        this.cache = new Map(); // Client-side audio cache

        // Queue for sequential auto-play
        this._queue = [];       // Array of { text, button, resetFn }
        this._processing = false;

        // Streaming sentence-by-sentence TTS state
        this._streamSentencesSent = 0;  // chars of plain text already queued
        this._streamActive = false;
        this._streamButton = null;
        this._streamResetFn = null;
        this._streamDebounceTimer = null;

        // Check if TTS service is available
        this.checkAvailability();
    }

    async checkAvailability() {
        try {
            // Check user setting first — if TTS is disabled in settings, don't show buttons
            try {
                const settingsRes = await fetch('/api/auth/settings', { credentials: 'same-origin' });
                const settings = await settingsRes.json();
                if (settings.tts_enabled === false) {
                    this.available = false;
                    this._provider = 'disabled';
                    return;
                }
            } catch {}

            const response = await fetch('/api/tts/stats');
            const stats = await response.json();
            this.available = stats.available && stats.ready;
            this.playbackSpeed = stats.speed || 1;
            this._provider = stats.provider || 'disabled';
            this.autoPlay = stats.auto_play === true;
            this.autoPlayMode = stats.auto_play_mode || 'smart';
            this.wakeWordEnabled = stats.wake_word_enabled === true;
            this.wakeWord = stats.wake_word || 'RUFFS';

            if (stats.provider === 'browser') {
                this.useBrowserTTS = true;
                this.browserVoice = stats.voice || '';
                this.available = 'speechSynthesis' in window;
                if (!this.available) {
                    console.warn('TTS: browser mode selected but speechSynthesis not supported');
                }
            } else if (this.available) {
                this.useBrowserTTS = false;
            } else {
                console.warn('TTS: not available');
            }
        } catch (error) {
            console.error('Failed to check TTS availability:', error);
            this.available = false;
        }
    }

    extractPlainText(content) {
        // Strip <think>/<thinking> blocks (model reasoning)
        let cleaned = content.replace(/<think(?:ing)?[^>]*>[\s\S]*?(?:<\/think(?:ing)?>|`\/think`)/gi, '');

        // Create a temporary div to parse HTML/markdown
        const temp = document.createElement('div');
        temp.innerHTML = cleaned;

        // Remove code blocks
        temp.querySelectorAll('pre, code').forEach(el => el.remove());

        // Get text content
        let text = temp.textContent || temp.innerText || '';

        // Clean up markdown syntax
        text = text
            .replace(/#{1,6}\s/g, '') // Remove headers
            .replace(/\*\*(.+?)\*\*/g, '$1') // Remove bold
            .replace(/\*(.+?)\*/g, '$1') // Remove italic
            .replace(/\[(.+?)\]\(.+?\)/g, '$1') // Remove links
            .replace(/`(.+?)`/g, '$1') // Remove inline code
            .replace(/\n{3,}/g, '\n\n') // Normalize line breaks
            .trim();

        return speakableNames(text, this.wakeWord);
    }

    getCacheKey(text) {
        // Simple hash function for cache key
        let hash = 0;
        for (let i = 0; i < text.length; i++) {
            const char = text.charCodeAt(i);
            hash = ((hash << 5) - hash) + char;
            hash = hash & hash;
        }
        return hash.toString(36);
    }

    async synthesize(text, onProgress = null) {
        if (!this.available) {
            throw new Error('AI TTS service not available');
        }

        const plainText = this.extractPlainText(text);

        if (!plainText) {
            throw new Error('No text to synthesize');
        }

        // Browser TTS doesn't use synthesize — handled directly in play()
        if (this.useBrowserTTS) {
            return '__browser_tts__';
        }

        const cacheKey = this.getCacheKey(plainText);

        // Check cache first
        if (this.cache.has(cacheKey)) {
            return this.cache.get(cacheKey);
        }

        try {
            if (onProgress) onProgress('synthesizing');

            const response = await fetch('/api/tts/synthesize', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({
                    text: plainText,
                    format: 'audio'
                })
            });

            if (!response.ok) {
                const error = await response.json();
                throw new Error(error.detail?.message || 'Synthesis failed');
            }

            const audioBlob = await response.blob();
            const audioUrl = URL.createObjectURL(audioBlob);

            // Cache the result
            this.cache.set(cacheKey, audioUrl);

            if (onProgress) onProgress('complete');

            return audioUrl;

        } catch (error) {
            if (onProgress) onProgress('error');
            throw error;
        }
    }

    _findBrowserVoice() {
        const voices = window.speechSynthesis.getVoices();
        if (this.browserVoice) {
            const target = this.browserVoice.toLowerCase();
            // Try exact match first, then partial
            const chosen = voices.find(v => v.name.toLowerCase() === target) ||
                   voices.find(v => v.name.toLowerCase().includes(target));
            if (chosen) return chosen;
        }
        return this._bestBrowserVoice(voices);
    }

    // RUFFS: sin voz elegida, la más natural del dispositivo en el idioma de
    // la página (Edge trae voces «Online (Natural)», Android las de Google en
    // red, Mac las «Premium/Enhanced»). La voz por defecto suele ser la más robótica.
    _bestBrowserVoice(voices) {
        if (!voices || !voices.length) return null;
        const lang = ((document.documentElement.lang || navigator.language || 'es') + '').toLowerCase().slice(0, 2);
        const same = voices.filter(v => (v.lang || '').toLowerCase().startsWith(lang));
        if (!same.length) return null;
        const score = (v) => {
            const n = (v.name || '').toLowerCase();
            let s = 0;
            if (/natural|neural|online|premium|enhanced|wavenet|studio/.test(n)) s += 10;
            if (/google/.test(n)) s += 4;
            if (/(es-cl|chile)/.test((v.lang || '').toLowerCase() + ' ' + n)) s += 3;
            else if (/(es-419|es-mx|es-us|mexic|latin)/.test((v.lang || '').toLowerCase() + ' ' + n)) s += 2;
            if (v.localService === false) s += 1;
            if (/compact|espeak|robot/.test(n)) s -= 10;
            return s;
        };
        return same.slice().sort((a, b) => score(b) - score(a))[0];
    }

    /** Divide lo que se va a decir en frases (la primera, corta: empieza antes). */
    splitForSpeech(text) {
        const t = String(text || '').replace(/\s+/g, ' ').trim();
        if (!t) return [];
        // OpenRouter cobra (o descuenta del límite diario de los modelos gratis)
        // por petición: ahí se pide todo en una sola.
        if (this._provider === 'openrouter') return [t];
        const parts = t.split(/(?<=[.!?…;:])\s+(?=[^\s])/u);
        const out = [];
        let cur = '';
        for (const p of parts) {
            const limit = out.length === 0 ? 90 : 320;
            if (cur && (cur.length + p.length + 1) > limit) { out.push(cur); cur = p; }
            else cur = cur ? cur + ' ' + p : p;
        }
        if (cur) out.push(cur);
        return out;
    }

    /** Versión para escuchar (resumen si hace falta), guardada por mensaje. */
    async spokenFor(text, modeOverride) {
        const mode = modeOverride || this.autoPlayMode || 'smart';
        const key = mode + ':' + this.getCacheKey(String(text || ''));
        this._spokenCache = this._spokenCache || new Map();
        if (this._spokenCache.has(key)) return this._spokenCache.get(key);
        const job = (async () => {
            try {
                const r = await fetch('/api/tts/spoken', {
                    method: 'POST', credentials: 'same-origin',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ text: text, mode: mode }),
                });
                if (r.ok) {
                    const j = await r.json();
                    if (j && typeof j.speech === 'string' && j.speech.trim()) return j.speech;
                }
            } catch (e) { /* sin servidor: se lee la respuesta tal cual */ }
            return null;
        })();
        this._spokenCache.set(key, job);
        const res = await job;
        if (res === null) this._spokenCache.delete(key);   // reintentar la próxima vez
        return res === null ? this.extractPlainText(text) : res;
    }

    /** Encola un texto ya preparado, frase a frase; el botón vuelve a «play» al final. */
    enqueueSpeech(speech, button, resetFn, onDone = null) {
        const chunks = this.splitForSpeech(speech);
        if (!chunks.length) { if (resetFn) resetFn(); if (onDone) onDone(); return; }
        chunks.forEach((c, i) => {
            const last = i === chunks.length - 1;
            this._queue.push({ text: c, button, resetFn, last, onDone: last ? onDone : null });
        });
        if (!this._processing) this._processQueue();
    }

    /**
     * Botón ▶ de un mensaje: lee lo mismo que la lectura automática (un
     * resumen hablado si la respuesta trae tablas, código, listas o es
     * larga), no el texto entero palabra por palabra.
     */
    async speakMessage(text, button, resetFn) {
        const ICON_LOADING = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><circle cx="12" cy="12" r="9" stroke-dasharray="42" stroke-dashoffset="12" stroke-linecap="round"><animateTransform attributeName="transform" type="rotate" from="0 12 12" to="360 12 12" dur="0.8s" repeatCount="indefinite"/></circle></svg>';
        const token = this._speakToken = (this._speakToken || 0) + 1;
        if (button) { button.innerHTML = ICON_LOADING; button.classList.add('loading'); button.title = 'Preparando la lectura…'; }
        const speech = await this.spokenFor(text);
        if (token !== this._speakToken) return;   // se pulsó detener u otro ▶ mientras tanto
        this.enqueueSpeech(speech, button, resetFn);
    }

    // Una sola síntesis por frase aunque se pida dos veces (precarga + reproducción).
    _synthOnce(text) {
        this._inflight = this._inflight || new Map();
        const key = this.getCacheKey(this.extractPlainText(text));
        if (this.cache.has(key)) return Promise.resolve(this.cache.get(key));
        if (this._inflight.has(key)) return this._inflight.get(key);
        const p = this.synthesize(text).finally(() => this._inflight.delete(key));
        this._inflight.set(key, p);
        return p;
    }

    async play(text) {
        // Stop current audio if playing
        this.stop();

        const plainText = this.extractPlainText(text);
        if (!plainText) return;

        if (this.useBrowserTTS) {
            return this._playBrowser(plainText);
        }

        try {
            const audioUrl = await this.synthesize(text);

            this.currentAudio = new Audio(audioUrl);
            await this.currentAudio.play();
            this.isPlaying = true;
            // Note: onended should be set by the caller (addAITTSButton)
            // to reset button state when audio finishes

        } catch (error) {
            console.error('Failed to play audio:', error);
            throw error;
        }
    }

    _playBrowser(plainText) {
        return new Promise((resolve, reject) => {
            const utterance = new SpeechSynthesisUtterance(plainText);
            const voice = this._findBrowserVoice();
            if (voice) utterance.voice = voice;
            utterance.rate = this.playbackSpeed;

            utterance.onend = () => {
                this.isPlaying = false;
                resolve();
            };
            utterance.onerror = (e) => {
                this.isPlaying = false;
                reject(new Error('Browser TTS error: ' + e.error));
            };

            window.speechSynthesis.speak(utterance);
            this.isPlaying = true;
        });
    }

    stop() {
        // Una lectura que aún se estaba preparando (resumen) ya no debe sonar.
        this._speakToken = (this._speakToken || 0) + 1;
        // Cancel streaming TTS
        this._streamActive = false;
        if (this._streamDebounceTimer) {
            clearTimeout(this._streamDebounceTimer);
            this._streamDebounceTimer = null;
        }
        this._streamSentencesSent = 0;

        // Clear the entire queue and reset all queued buttons
        for (const item of this._queue) {
            if (item.resetFn) item.resetFn();
        }
        this._queue = [];
        this._processing = false;

        if (this.useBrowserTTS) {
            window.speechSynthesis.cancel();
            this.isPlaying = false;
        }
        if (this.currentAudio) {
            this.currentAudio.pause();
            this.currentAudio.currentTime = 0;
            this.currentAudio = null;
            this.isPlaying = false;
        }
    }

    /**
     * Enqueue a message for auto-play. Plays sequentially — each message
     * finishes before the next starts. Stopping any message clears the queue.
     */
    // RUFFS: lectura automática de la respuesta FINAL (no lo que RUFFS va
    // escribiendo mientras trabaja). Si trae tablas, código, listas o es larga,
    // el servidor prepara un resumen para escuchar; ese texto solo se oye: el
    // chat sigue mostrando la respuesta normal.
    // opts.force: leer aunque la lectura automática esté apagada (le hablaste
    // por voz: modo conversación). opts.onDone: al terminar de decirlo entero.
    async speakFinal(text, button, resetFn, opts = {}) {
        const onDone = typeof opts.onDone === 'function' ? opts.onDone : null;
        if (!this.available || this._provider === 'disabled') { if (onDone) onDone(); return; }
        if (button) { button.classList.add('loading'); button.title = 'Preparando la lectura…'; }
        const token = this._speakToken = (this._speakToken || 0) + 1;
        const speech = await this.spokenFor(text);
        if (token !== this._speakToken) return;
        if (!this.autoPlay && !opts.force) { if (button) button.classList.remove('loading'); return; }
        this.enqueueSpeech(speech, button, resetFn, onDone);
    }

    enqueue(text, button, resetFn) {
        this._queue.push({ text, button, resetFn });
        if (!this._processing) {
            this._processQueue();
        }
    }

    async _processQueue() {
        if (this._processing) return;
        this._processing = true;

        while (this._queue.length > 0) {
            const item = this._queue[0];
            // Mientras suena esta frase se prepara la siguiente: sin silencios entre frases.
            const next = this._queue[1];
            if (next && !this.useBrowserTTS) this._synthOnce(next.text).catch(() => {});
            try {
                await this._playQueueItem(item);
            } catch (err) {
                console.error('TTS queue item error:', err);
            }
            if (this._queue.length > 0 && this._queue[0] === item) {
                this._queue.shift();
            }
            if (!this._processing) return;
        }

        this._processing = false;
    }

    async _playQueueItem(item) {
        const { text, resetFn } = item;
        const button = item.button || (item.button = document.createElement('button'));
        this.currentText = text;
        const ICON_LOADING = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><circle cx="12" cy="12" r="9" stroke-dasharray="42" stroke-dashoffset="12" stroke-linecap="round"><animateTransform attributeName="transform" type="rotate" from="0 12 12" to="360 12 12" dur="0.8s" repeatCount="indefinite"/></circle></svg>';
        var ICON_STOP = '<svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" stroke="none"><rect x="5" y="5" width="14" height="14" rx="2"/></svg>';

        button.innerHTML = ICON_LOADING;
        button.classList.add('loading');
        button.style.color = '#ccc';
        button.title = 'Preparando…';

        try {
            if (!this._processing) return;

            let audioUrl = null;
            let viaDevice = this.useBrowserTTS;
            if (!viaDevice) {
                try {
                    audioUrl = await this._synthOnce(text);
                } catch (err) {
                    // RUFFS: sin internet o la voz del servidor falló → la del
                    // dispositivo, para que RUFFS no se quede mudo.
                    if (!('speechSynthesis' in window)) throw err;
                    console.warn('TTS del servidor falló; se usa la voz del dispositivo:', err && err.message);
                    viaDevice = true;
                }
            }

            if (!this._processing) return;

            button.innerHTML = ICON_STOP;
            button.classList.remove('loading');
            button.classList.add('playing');
            button.title = 'Detener';

            if (viaDevice) {
                const plainText = this.extractPlainText(text);
                await this._playBrowser(plainText);
            } else {
                if (this.currentAudio) {
                    this.currentAudio.pause();
                    this.currentAudio = null;
                }

                await new Promise((resolve, reject) => {
                    const audio = new Audio(audioUrl);
                    if (this._provider === 'local' && this.playbackSpeed !== 1) {
                        audio.playbackRate = this.playbackSpeed;
                    }
                    this.currentAudio = audio;
                    audio.onended = () => {
                        this.isPlaying = false;
                        if (this.currentAudio === audio) this.currentAudio = null;
                        resolve();
                    };
                    audio.onerror = (e) => {
                        this.isPlaying = false;
                        if (this.currentAudio === audio) this.currentAudio = null;
                        reject(new Error('Audio playback error'));
                    };
                    audio.onpause = () => {
                        if (this.currentAudio !== audio) {
                            resolve();
                        }
                    };
                    audio.play().then(() => {
                        this.isPlaying = true;
                    }).catch(reject);
                });
            }
        } finally {
            this.currentText = '';
            // Una lectura en varias frases: el botón vuelve a ▶ al terminar la última.
            if (resetFn && (item.last !== false || !this._processing)) resetFn();
            // Terminó de decirlo entero (no se detuvo): avisar (modo conversación).
            if (item.onDone && this._processing) { const cb = item.onDone; setTimeout(() => { try { cb(); } catch (_) {} }, 250); }
        }
    }

    // ── Streaming TTS (sentence-by-sentence) ──

    streamingStart() {
        this._streamSentencesSent = 0;
        this._streamActive = true;
        this._streamButton = null;
        this._streamResetFn = null;
    }

    streamingUpdate(accumulatedText) {
        if (!this._streamActive || !this.available || !this.autoPlay) return;
        if (this._streamDebounceTimer) return;
        this._streamDebounceTimer = setTimeout(() => {
            this._streamDebounceTimer = null;
            try {
                this._processStreamingSentences(accumulatedText);
            } catch (e) {
                console.error('TTS streaming error (non-fatal):', e);
                this._streamActive = false;
            }
        }, 150);
    }

    _processStreamingSentences(accumulatedText) {
        if (!this._streamActive) return;

        var text = accumulatedText
            .replace(/```[\s\S]*?```/g, '')
            .replace(/```[\s\S]*$/g, '');

        var plainText = this.extractPlainText(text);
        if (!plainText || plainText.length <= this._streamSentencesSent) return;

        var newRegion = plainText.substring(this._streamSentencesSent);

        var sentences = [];
        var current = '';
        for (var i = 0; i < newRegion.length; i++) {
            current += newRegion[i];
            var ch = newRegion[i];
            var next = newRegion[i + 1];
            if ((ch === '.' || ch === '!' || ch === '?') && next && /\s/.test(next)) {
                var lastWord = current.trim().split(/\s/).pop() || '';
                if (/^\d+\.$/.test(lastWord)) continue;
                if (/^[A-Z][a-z]?\.$/.test(lastWord)) continue;
                sentences.push(current.trim());
                current = '';
            }
        }

        if (sentences.length === 0) return;

        var advancedChars = 0;
        for (var j = 0; j < sentences.length; j++) {
            var sentence = sentences[j];
            if (sentence.length < 15) {
                advancedChars += sentence.length + 1;
                continue;
            }
            var btn = this._streamButton || this._createPlaceholderButton();
            var resetFn = this._streamResetFn || function() {};
            this.enqueue(sentence, btn, resetFn);
            advancedChars += sentence.length + 1;
        }

        this._streamSentencesSent += advancedChars;
    }

    _createPlaceholderButton() {
        var btn = document.createElement('button');
        btn.style.display = 'none';
        btn.className = 'ai-tts-button streaming-placeholder';
        return btn;
    }

    streamingAttachButton(button, resetFn) {
        this._streamButton = button;
        this._streamResetFn = resetFn;
        for (var i = 0; i < this._queue.length; i++) {
            if (this._queue[i].button && this._queue[i].button.classList.contains('streaming-placeholder')) {
                this._queue[i].button = button;
                this._queue[i].resetFn = resetFn;
            }
        }
    }

    streamingEnd(finalText) {
        if (!this._streamActive) return;
        this._streamActive = false;
        if (this._streamDebounceTimer) {
            clearTimeout(this._streamDebounceTimer);
            this._streamDebounceTimer = null;
        }

        var text = finalText
            .replace(/```[\s\S]*?```/g, '')
            .replace(/```[\s\S]*$/g, '');

        var plainText = this.extractPlainText(text);
        if (!plainText) return;

        var remaining = plainText.substring(this._streamSentencesSent).trim();
        if (remaining.length >= 15) {
            var btn = this._streamButton || this._createPlaceholderButton();
            var resetFn = this._streamResetFn || function() {};
            this.enqueue(remaining, btn, resetFn);
        }
        this._streamSentencesSent = 0;
    }

    // ── RUFFS: lectura en vivo (modo conversación) ──────────────────────────
    // En un turno por voz el modelo contesta en estilo hablado; aquí se lee
    // cada frase apenas está completa, sin esperar la respuesta entera ni un
    // resumen aparte. En modo agente, el texto de una ronda que termina en una
    // herramienta («voy a buscar…») puede alcanzar a decirse: suena como un
    // avance. Se para en la línea «---» (lo de abajo es solo para la pantalla)
    // y si aparece una tabla o código, eso se resume al final.
    startLive(opts = {}) {
        const mgr = this;
        const holdMs = opts.agent ? 900 : 0;
        const st = { text: '', spoken: 0, nonProse: false, timer: null, roundSpoke: false, ended: false };
        const clean = (t) => {
            let c = String(t || '');
            // Modelos que piensan sin abrir la etiqueta: todo lo anterior a </think> es razonamiento.
            const close = c.search(/<\/think(?:ing)?>/i);
            if (close !== -1 && !/<think(?:ing)?[^>]*>/i.test(c.slice(0, close))) c = c.slice(close).replace(/^<\/think(?:ing)?>/i, '');
            return c.replace(/<think(?:ing)?[^>]*>[\s\S]*?(?:<\/think(?:ing)?>|$)/gi, '')
                .replace(/<\/think(?:ing)?>/gi, '')
                // Encabezados de razonamiento que algunos modelos escriben como texto.
                .replace(/^\s*(?:\*\*)?(?:thinking process|thought process|reasoning|razonamiento)(?:\*\*)?\s*:?[\s\S]*?(?:\n\s*\n|$)/i, '');
        };
        // Idioma: si le hablaste en español, no leer frases en inglés (suelen ser
        // notas internas del modelo).
        const EN = /\b(?:the|and|to|is|are|you|i|i'll|let|me|my|user|will|need|should|check|now|this|that|with|for|of|it|be|we|let's|okay|first)\b/gi;
        const ES = /\b(?:el|la|los|las|de|del|que|y|en|para|tu|tus|es|un|una|por|con|ya|te|lo|se|mañana|hoy|aquí|está|son)\b/gi;
        const reqES = ((String(opts.request || '').match(ES) || []).length >= (String(opts.request || '').match(EN) || []).length);
        const foreign = (sent) => {
            if (!reqES) return false;
            const en = (sent.match(EN) || []).length, es = (sent.match(ES) || []).length;
            return en >= 2 && en > es;
        };
        // Solo la parte «para oír»: hasta la línea ---.
        const spokenPart = (t) => {
            const c = clean(t);
            const m = c.match(/^\s*(?:---+|\*\*\*+|___+)\s*$/m);
            return { text: m ? c.slice(0, m.index) : c, cut: !!m };
        };
        const sentences = (plain) => {
            const parts = plain.replace(/\s+/g, ' ').trim().split(/(?<=[.!?…])\s+(?=\S)/u);
            return parts.filter(Boolean);
        };
        const flush = () => {
            st.timer = null;
            if (st.ended) return;
            const { text, cut } = spokenPart(st.text);
            if (/```|^\s*\|.*\|\s*$/m.test(text)) { st.nonProse = true; return; }
            // Modo agente: no se lee en vivo. Lo que escribe entre pasos son notas
            // y hasta un «¡Listo!» puede ir seguido de más herramientas (visto en
            // uso real: leyó un cierre y después la respuesta final de nuevo).
            // Se lee una sola vez, cuando la tarea terminó.
            if (opts.agent) return;
            const sents = sentences(mgr.extractPlainText(text));
            // La última puede estar a medias (salvo que ya llegó la línea ---).
            const complete = cut ? sents : sents.slice(0, Math.max(0, sents.length - 1));
            const freshAll = complete.slice(st.spoken);
            if (!freshAll.length) return;
            st.spoken += freshAll.length;
            const fresh = freshAll.filter(f => !foreign(f));
            if (!fresh.length) return;
            st.roundSpoke = true;
            fresh.forEach(f => mgr._queue.push({ text: f, button: null, resetFn: null, last: false }));
            // Generar ya cada frase (no esperar a que termine la anterior): sin silencios.
            if (!mgr.useBrowserTTS) fresh.forEach(f => mgr._synthOnce(f).catch(() => {}));
            if (!mgr._processing) mgr._processQueue();
        };
        return {
            update(roundText) {
                if (st.ended) return;
                st.text = String(roundText || '');
                if (holdMs) { if (!st.timer) st.timer = setTimeout(flush, holdMs); }
                else flush();
            },
            // Empezó una herramienta: el texto de esta ronda era un aviso, no la respuesta.
            toolStarted() {
                if (st.timer) { clearTimeout(st.timer); st.timer = null; }
                const spoke = st.roundSpoke;
                st.text = ''; st.spoken = 0; st.nonProse = false; st.roundSpoke = false;
                return spoke;
            },
            newRound() {
                if (st.timer) { clearTimeout(st.timer); st.timer = null; }
                st.text = ''; st.spoken = 0; st.nonProse = false; st.roundSpoke = false;
            },
            // Llegó la respuesta final: decir lo que falta y avisar al terminar.
            async finish(finalText, onDone) {
                if (st.timer) { clearTimeout(st.timer); st.timer = null; }
                st.ended = true;
                const { text } = spokenPart(finalText != null ? finalText : st.text);
                let rest = '';
                const plainAll0 = mgr.extractPlainText(text);
                const listy = /^\s*(?:[-*•]|\d+[.)])\s+/m.test(text) || /^\s*#{1,6}\s/m.test(text) || /https?:\/\/|\.(?:docx?|xlsx?|pdf|pptx?|txt|csv)\b/i.test(text);
                if (st.spoken === 0 && (plainAll0.length > 450 || listy)) {
                    // Larga o con listas/títulos/archivos: un resumen hablado (2–4
                    // frases); el detalle queda en pantalla. Visto en uso real: leía
                    // ~30 frases, los números de la lista sueltos y nombres de archivo.
                    rest = await mgr.spokenFor(text, 'summary');
                } else if (st.nonProse || /```|^\s*\|.*\|\s*$/m.test(text)) {
                    // Hay tabla o código: lo que no se alcanzó a decir, resumido para oír.
                    const plainAll = sentences(mgr.extractPlainText(text.replace(/```[\s\S]*?(?:```|$)/g, ' ')));
                    const remaining = plainAll.slice(st.spoken).join(' ');
                    if (remaining.trim()) rest = st.spoken ? remaining : await mgr.spokenFor(text);
                } else {
                    const left = sentences(mgr.extractPlainText(text)).slice(st.spoken);
                    const ok = left.filter(f => !foreign(f));
                    rest = (ok.length ? ok : left).join(' ');
                }
                const chunks = mgr.splitForSpeech(rest);
                if (chunks.length) {
                    chunks.forEach((c, i) => mgr._queue.push({ text: c, button: null, resetFn: null, last: i === chunks.length - 1, onDone: i === chunks.length - 1 ? onDone : null }));
                    if (!mgr.useBrowserTTS) chunks.forEach(c => mgr._synthOnce(c).catch(() => {}));
                    if (!mgr._processing) mgr._processQueue();
                } else if (mgr._queue.length) {
                    const lastItem = mgr._queue[mgr._queue.length - 1];
                    lastItem.last = true; lastItem.onDone = onDone;
                } else if (onDone) {
                    // Ya terminó de hablar (o no había nada): seguir la conversación.
                    const wait = () => (mgr._processing || mgr.isPlaying) ? setTimeout(wait, 200) : onDone();
                    wait();
                }
            },
            get spokeSomething() { return st.spoken > 0; },
        };
    }

    clearCache() {
        for (const url of this.cache.values()) {
            URL.revokeObjectURL(url);
        }
        this.cache.clear();
    }
}

// Create global AI TTS manager instance
window.aiTTSManager = new AITTSManager();

// Function to add AI TTS button to a message element's action bar
export function addAITTSButton(messageElement, text) {
    if (!window.aiTTSManager.available || window.aiTTSManager._provider === 'disabled') {
        return;
    }

    if (messageElement.querySelector('.ai-tts-button')) {
        return;
    }

    // Find the msg-actions container in the footer
    const actions = messageElement.querySelector('.msg-actions');
    if (!actions) return;

    var ICON_PLAY = '<svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" stroke="none"><polygon points="6 3 20 12 6 21 6 3"/></svg>';
    var ICON_STOP = '<svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" stroke="none"><rect x="5" y="5" width="14" height="14" rx="2"/></svg>';
    var ICON_LOADING = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><circle cx="12" cy="12" r="9" stroke-dasharray="42" stroke-dashoffset="12" stroke-linecap="round"><animateTransform attributeName="transform" type="rotate" from="0 12 12" to="360 12 12" dur="0.8s" repeatCount="indefinite"/></circle></svg>';

    const playButton = document.createElement('button');
    playButton.className = 'ai-tts-button';
    playButton.type = 'button';
    playButton.title = 'Escuchar';
    playButton.innerHTML = ICON_PLAY;
    playButton.style.cssText = 'background:none;border:none;color:#6b7280;cursor:pointer;padding:2px 6px;border-radius:4px;transition:color .15s;line-height:1;display:inline-flex;align-items:center;';

    playButton.addEventListener('mouseenter', () => { playButton.style.color = '#ccc'; });
    playButton.addEventListener('mouseleave', () => {
        if (!playButton.classList.contains('playing') && !playButton.classList.contains('loading')) playButton.style.color = '#6b7280';
    });

    function resetButton() {
        playButton.innerHTML = ICON_PLAY;
        playButton.classList.remove('playing', 'loading');
        playButton.style.color = '#6b7280';
        playButton.title = 'Escuchar';
    }

    playButton.addEventListener('click', async (e) => {
        e.stopPropagation();
        const mgr = window.aiTTSManager;

        if (mgr.isPlaying || mgr._processing || playButton.classList.contains('loading')) {
            mgr.stop();
            resetButton();
            return;
        }

        // RUFFS: lo mismo que la lectura automática (resumen hablado si la
        // respuesta es larga o trae tablas/código), no el texto entero.
        mgr.speakMessage(text, playButton, resetButton);
    });

    actions.appendChild(playButton);
}

// Stop audio when navigating away
window.addEventListener('beforeunload', () => {
    if (window.aiTTSManager) {
        window.aiTTSManager.stop();
    }
});

export { AITTSManager };

const ttsModule = { AITTSManager, addAITTSButton };
export default ttsModule;

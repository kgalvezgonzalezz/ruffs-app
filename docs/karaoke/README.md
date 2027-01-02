# Karaoke

MCP integrado (`mcp_servers/karaoke`) que convierte una canción en un video de karaoke. Adjunta un MP3 en el chat y pide
«hazme un karaoke de esta canción». Todo se procesa en el equipo, en la CPU: a internet solo salen el título, el artista y
la duración, para buscar la letra.

También sirve un enlace: «hazme el karaoke de https://youtu.be/…». RUFFS baja primero el MP3 con el MCP **yt-dlp** y luego
hace el karaoke con ese archivo. Descarga solo contenido que tengas derecho a usar.

Si pides dos veces la misma canción con las mismas opciones, RUFFS sigue con el karaoke que ya está en marcha en vez de
crear otro. Escribir «detente» en ese chat lo cancela.

## Qué entrega

* **MP4** 1080p a 30 cuadros (H.264 + AAC): portada, letra que se pinta letra por letra, cuenta regresiva antes de cantar,
  aviso en las pausas instrumentales y una pantalla final de 3 segundos «Hecho en RUFFS» con el logo animado.
* **MP3** instrumental (320 kbps). `separar_voz` entrega solo las pistas: instrumental y voz.

## Cómo funciona

1. **Separar la voz** con Mel-Band RoFormer (`separar.py`). El instrumental es la canción menos la voz.
2. **Letra** (`letra.py`, `escuchar.py`): busca en LRCLIB (y lyrics.ovh), y Whisper escucha la voz aislada. Gana la letra
   que coincide con lo que se oye; si ninguna coincide, se usa lo transcrito y se avisa. Se agregan los coros que se repiten
   y se quitan los versos que esa grabación no canta. Los versos que no se pudieron confirmar quedan marcados «en duda».
3. **Sincronizar** cada letra con la voz (`alinear.py`): alineación forzada CTC con anclas de Whisper y del LRC.
4. **Video** (`fondos.py`, `video.py`): seis fondos animados (aurora, atardecer, oceano, neon, galaxia, luces) o una imagen
   propia. Detrás de la letra la luz tiene un tope, y la letra lleva borde oscuro y sombra: se lee sobre cualquier fondo.

## Herramientas

`crear_karaoke`, `separar_voz`, `estado_karaoke`, `ver_letra`, `corregir_karaoke`, `buscar_letra`, `listar_karaokes`, `carpeta_karaokes`,
`cancelar_karaoke`, `borrar_karaoke`.

* **Varias voces:** cada cantante tiene su color. Se indica con `quien_canta="1-8: Ana; 9-12: Luis"` (números de
  `ver_letra`, que muestra el tono de cada verso como pista) o con líneas `[Ana]` dentro de la letra.
* **Corregir** no vuelve a separar la voz: solo rehace lo necesario.
* **Cambiar el tono:** «dos tonos más abajo» al crearlo, o «súbele medio tono» a uno ya hecho. La música sube o baja hasta
  6 tonos sin cambiar de velocidad, así la letra sigue sincronizada. `semitonos`: medio tono = 1, un tono = 2.
* **coros:** `quitar` (instrumental limpio) o `mantener`. **voz_guia:** 0-100. **calidad:** `maxima` o `rapida`.

El trabajo va en un proceso aparte con prioridad baja, de a uno. Al terminar, RUFFS retoma el chat y entrega los archivos.
Los proyectos quedan en `data/karaoke/proyectos/`. Con `carpeta_karaokes` se elige otra carpeta o disco: los archivos terminados
se mueven allí, sin dejar otra copia (`destino.py`, compartido con tablaturas). Todo lo demás queda en `data/karaoke/proyectos/` y los modelos en `data/karaoke/modelos/`.

## Modelos (se descargan una vez, con versión fijada y SHA-256)

| Uso | Modelo | Tamaño | Licencia |
|---|---|---|---|
| Voz, calidad máxima | Mel-Band RoFormer de Kimberley Jensen, ONNX (`phuongnse/mel-roformer-kim-onnx`) | 464 MB | MIT |
| Voz rápida y coros | Mel-Band RoFormer Duality + KARA 2 (`musetric/mel-band-roformer-duality-kara2-student-onnx`) | 242 MB | Apache-2.0 |
| Sincronía | OmniASR CTC 300M (`SajayR/omniasr-ctc-300m-forced-aligner`) | 367 MB | Apache-2.0 |
| Escuchar la letra | Whisper large-v3-turbo o small, el mismo que usa RUFFS | 1,6 GB / 0,5 GB | MIT |

## Mediciones

Separación, 10 canciones de MUSDB18 (mediana de SDR, más es mejor):

| Modelo | Voz | Instrumental |
|---|---|---|
| Kim (`maxima`) | 13,7 dB | 16,3 dB |
| Duality | 13,4 dB | 15,9 dB |
| Duality + KARA 2 (`rapida`) | 12,6 dB | 15,0 dB |

Sincronización contra los tiempos reales de cada palabra (JamendoLyrics, dos canciones):

| Canción | Error mediano del inicio | A menos de 0,1 s | 0,2 s | 0,3 s |
|---|---|---|---|---|
| Español (212 palabras) | 0,03 s | 93 % | 100 % | 100 % |
| Inglés (440 palabras) | 0,04 s | 90 % | 96 % | 98 % |

Contraste del texto blanco con el fondo, en el momento más claro de los seis temas: al menos 6:1.

## Derechos

El karaoke usa la canción y la letra que aporta el usuario: es para uso personal, o con permiso de quien tenga los derechos.

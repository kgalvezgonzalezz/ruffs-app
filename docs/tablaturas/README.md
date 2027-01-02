# Tablaturas

MCP integrado (`mcp_servers/tablaturas`) que enseña a tocar una canción. Adjunta un MP3, o pega un enlace, y pide «hazme la
tablatura de esta canción», «enséñame a tocarla en bajo» o «quiero el piano tipo Synthesia». Todo se procesa en el equipo, en
la CPU; a internet solo se sale para bajar los modelos la primera vez (unos 420 MB).

Con un enlace, RUFFS baja primero el MP3 con el MCP **yt-dlp**. Descarga solo contenido que tengas derecho a usar.

## Qué entrega

* **Un MP4 por instrumento**, a 60 cuadros, con la canción de fondo:
  * *Guitarra y bajo:* la tablatura corre arriba y la cámara sigue a la mano por el mástil. Los próximos dedos se anuncian con
    un aro que se cierra justo cuando hay que tocar. Vertical (1080×1920) u horizontal.
  * *Piano:* las notas caen sobre el teclado, con un color por mano y el nombre de cada nota. Horizontal o vertical.
* **La tablatura en texto** (`.txt`) y **las notas en MIDI** (`.mid`), para abrirlas en Guitar Pro, MuseScore o un DAW.

Si hay dos guitarras, una a cada lado del estéreo, salen por separado. Si suenan al centro las dos, van juntas en una parte.

## Qué tan bien acierta

Es una transcripción automática: **revísala con el oído**. Medido con fragmentos de 30 s de 4 a 6 canciones sintéticas con banda
completa (BabySlakh), contando como acierto la nota correcta a ±50 ms (F1; 1,00 es perfecto). Es una muestra chica:

| Instrumento | Dentro de una banda | Grabado solo |
| --- | --- | --- |
| Bajo | 0,88 (una de las seis canciones, solo 0,42: el bajo casi no se oía) | 0,81 – 1,00 |
| Piano | 0,58 | 0,79 – 0,97 |
| Guitarra | 0,50 | 0,64 – 0,68 |

* El **traste** es una elección: la misma nota se toca en varios lugares. RUFFS elige la digitación más cómoda, que puede no
  ser la del artista.
* Los **H/P** (ligados) son una estimación. No detecta bends, slides, armónicos, palm mute ni cejillas móviles.
* El **pulso** puede salir al doble o a la mitad en canciones difíciles; solo afecta a las barras de compás.
* `detalle` cambia cuántas notas entran: súbelo si faltan, bájalo si sobran.

## Cómo funciona

1. **Separar** la canción en seis pistas con HT-Demucs (`transcribir.py`).
2. **Escuchar** cada pista con un modelo de su instrumento (el bajo usa el de guitarra). Para guitarra y piano se promedia con mezclas
   que incluyen lo que el separador mandó a otra pista, y **Basic Pitch** (Spotify) da un segundo voto a las notas dudosas.
3. **Compases** con Beat This! (`compas.py`).
4. **Digitación** (`trastes.py`): detecta la afinación y elige cuerda y traste para que la mano se mueva lo menos posible.
   En piano, `teclado.py` reparte las manos.
5. **Video** (`mastil.py`, `teclado.py`, `dibujo.py`). La guitarra y el bajo son un diseño propio: `instrumento.py`, en esta
   carpeta, es el guion de Blender que generó las imágenes de `recursos/`. RUFFS no necesita Blender para usarlas.

## Herramientas

`crear_tablatura`, `estado_tablatura`, `ver_tablatura`, `corregir_tablatura`, `listar_tablaturas`, `carpeta_tablaturas`, `cancelar_tablatura`,
`borrar_tablatura`.

* **Practicar:** `velocidad` 40-100 (más lento, mismo tono) y `audio_del_video`: `original`, `resaltar`, `sin_instrumento`
  (para tocar encima) o `solo`.
* **Corregir** notas: `ver_tablatura` las numera y `corregir_tablatura` acepta «12: 2/5» (cuerda 2, traste 5), «borrar 12-20»
  y «+ 1:23.4 2/5 0.3». Solo se rehace el video de esa parte.
* **Afinación:** la detecta; también se puede indicar («drop D», «medio tono abajo», «D2 A2 D3 G3 B3 E4»).

Los archivos quedan en `data/tablaturas`. «Detente» en el chat cancela el trabajo, y luego se puede retomar.

## Modelos

Con la versión fijada y su SHA-256 comprobado (`modelos.py`): HT-Demucs 6s de Meta (código MIT; sus autores publicaron los
pesos con fines de investigación), guitarra de Riley, Edwards y Dixon (MIT), piano de Kong et al. (CC BY 4.0), Basic Pitch de
Spotify (Apache-2.0) y Beat This! de Foscarin et al. (MIT).

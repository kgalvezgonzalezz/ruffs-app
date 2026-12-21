# Armario virtual

Guarda fotos de tu ropa y tus accesorios, crea tu avatar con una foto tuya y vístelo:
al instante en 2D, o con una foto realista generada con IA gratis (Hugging Face).

Viene integrado en RUFFS de dos formas que comparten los mismos datos:

- **En el chat**, como MCP integrado (`Built-in: Armario virtual`, `mcp_servers/armario/server.py`):
  «guarda esta polera», «pruébame la polera con la falda», «ponme el reloj en la mano izquierda».
- **En la app** `/armario` (closet con perchas, avatar 2D animado, botón «✦ Verla realista»).

## Instalación

Lo básico y la prueba realista (`gradio_client`) ya vienen con RUFFS. Para quitar el fondo de
las fotos:

```bash
pip install -r requirements-optional.txt     # trae rembg
```

| Paquete | Para qué | Sin él |
|---|---|---|
| `rembg` | Quitar el fondo de prendas y avatar, en la CPU (baja un modelo de ~170 MB la primera vez) | Se guardan con su fondo |
| `gradio_client` | Prueba realista con Spaces de Hugging Face | Solo la vista 2D |

Opcional: `HF_TOKEN` con el token de una cuenta gratis de Hugging Face. Sin cuenta, la cuota
diaria de GPU se acaba con pocas pruebas.

## Qué se puede poner

| Categoría | Ejemplos | Foto realista |
|---|---|---|
| `superior` | polera, camisa, blusa, top | La viste la IA |
| `abrigo` | polerón, chaqueta, parka, sweater | La viste la IA |
| `inferior` | pantalón, jeans, falda, short | La viste la IA |
| `vestido` | vestido, enterito | La viste la IA |
| `calzado` | zapatos, zapatillas, botas, sandalias | Pegado, o con IA |
| `sombrero`, `lentes`, `aros`, `collar`, `bufanda`, `corbata`, `cinturon` | jockey, lentes de sol, cadena, humita… | Pegado, o con IA |
| `reloj`, `pulsera`, `bolso` | con mano: `lado` = izquierda / derecha | Pegado, o con IA |

La corbata solo se puede poner con una prenda de arriba (camisa o polera).

## Estilistas

En la app, el botón **Estilistas** abre un chat con 10 expertos. Cada uno tiene su propio
criterio (principios, paleta, prendas clave y qué evitar) y ve tu closet y lo que llevas puesto:

| Estilista | Estilo |
|---|---|
| Henry | Old money · hombre |
| Tomás | Casual · hombre |
| Valentina | Semi formal |
| Alejandro | Formal y etiqueta |
| Nico | Streetwear urbano |
| Ana | Minimalista · armario cápsula |
| Camila | Deportivo · athleisure |
| Catalina | Old money · mujer |
| Sofía | Casual · mujer |
| Martín | Oficina · business casual |

Arman outfits con tus prendas reales. Cuando proponen uno, aparece **✦ Ponérmelo** y la ropa
vuela a tu avatar. También te dicen qué te falta comprar para ese estilo. Usan el modelo que
tengas configurado en RUFFS (Ajustes → Modelos) y cada estilista guarda su conversación.

Para agregar o editar estilistas, cambia la lista `ESTILISTAS` en `mcp_servers/armario/estilistas.py`.
En el chat normal de RUFFS, la herramienta `estilista` da el mismo criterio («háblame como el
estilista formal»).

## Cómo funciona

1. **Avatar**: tu foto de cuerpo entero. Se le quita el fondo y se miden cabeza, hombros,
   cintura, cadera, muñecas y pies a partir de la silueta (`store.medir_cuerpo`). Con esas
   medidas, `store.ranuras` decide dónde va cada prenda, tanto en 2D como sobre la foto realista.
2. **Prueba realista** (`tryon.probar`), en la GPU de Hugging Face y no en la tuya:
   - La ropa la viste [Leffa](https://huggingface.co/spaces/franciszzj/Leffa) por capas
     (abajo o vestido → arriba → abrigo), con [IDM-VTON](https://huggingface.co/spaces/yisol/IDM-VTON)
     de respaldo para la parte de arriba.
   - Los accesorios y el calzado se pegan en su lugar según las medidas, al instante.
   - Con «✦ Accesorios con IA» (`accesorios_ia=true`) los pone
     [FLUX.1 Kontext](https://huggingface.co/spaces/black-forest-labs/FLUX.1-Kontext-Dev),
     de a 3 por llamada (~35 s cada una), con luz y sombras reales. Retoca un poco la cara.
     Si falla o no hay cuota, se pegan.
   - Cada resultado se guarda y se reutiliza: repetir un outfit sale al instante.
3. Los Spaces se pueden cambiar (por ejemplo, a un duplicado propio) con `RUFFS_ARMARIO_LEFFA`,
   `RUFFS_ARMARIO_IDM` y `RUFFS_ARMARIO_KONTEXT`.

## Datos y privacidad

Todo queda en `data/armario/` (o `RUFFS_ARMARIO_DIR`), que no se sube al repositorio:
`armario.db` (SQLite), `prendas/`, `avatar/` y `resultados/`.

Para la prueba realista, tu foto y las de tus prendas se envían a Spaces **públicos** de
Hugging Face. La vista 2D, el quitar fondo y las medidas corren en tu equipo, en la CPU.

## Límites conocidos

- Los modelos de prueba deforman textos y logos de las prendas.
- Los accesorios pegados se ven como recortes; para que se vean integrados, usa la opción con IA.
- Las medidas asumen una persona de pie y de frente. Con poses de lado, ajusta a mano
  en 2D (arrastrar, `+`/`−`, girar); el ajuste se guarda por prenda.

## Pruebas

```bash
python -m pytest tests/test_ruffs_armario.py
```

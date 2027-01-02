<p align="center"><img src="assets/gimel-256.png" width="128" alt="GIMEL"></p>

# GIMEL

Automatización de radio para Windows y Linux por **rotaciones horarias exactas**.
Cada hora se planifica entera: la señal horaria cae en punto, la publicidad en su
minuto y con su duración, y la música se elige y se cruza para que todo cuadre
sin cortes bruscos ni huecos.

*Full documentation in English: [README.md](README.md).*

## Los programas

| Programa | Qué hace | Dónde se instala |
|---|---|---|
| **GIMEL Playout** | La emisión: música, señales, publicidad, eventos y directo | El PC que emite |
| **GIMEL Producer** | Grabar tu voz sobre un programa pregrabado, aquí o desde otro PC | El PC del locutor |
| **GIMEL Traffic** | Anunciantes y campañas, repartidos entre los bloques | El mismo PC que el Playout |
| **GIMEL CUE Server** | Envía la cadena y sus CUE a las emisoras locales | La cabecera de la cadena |
| **GIMEL Nexus** | Emite la cadena y desconecta para la publicidad o la programación local | Cada emisora local |
| **GIMEL Link** | Audio en directo entre dos sitios, de ida y vuelta | El estudio y la unidad móvil |
| **GIMEL Control** | Todos los GIMEL en una ventana | Donde estés |
| **GIMEL Monitor** | Escucha las emisoras desde fuera y avisa si algo va mal | Un PC que *no* sea el que emite |

Una emisora sola solo necesita el primero.

## Instalar

**Windows.** Descarga `gimel-setup.exe` de la
[última versión](https://github.com/GimelBroadcast/gimel/releases/latest), ábrelo
y marca los programas que quieras en ese PC. No está firmado: si Windows avisa,
*Más información > Ejecutar de todas formas*. Para añadir o quitar un programa,
vuelve a abrir el instalador.

**Linux** (Ubuntu 22.04, Debian 12 o posteriores):

    sudo apt install ./gimel_1.4_amd64.deb

En otras distribuciones, descomprime `gimel-1.4-linux-x86_64.tar.gz` e instala
ffmpeg y PortAudio.

**Desde la 1.3**, instala encima. La configuración se convierte sola y la antigua
queda guardada como `config-1.3.json`. Si tienes un PC de reserva, actualiza los dos.

## Primeros pasos

1. En **Franjas > Programación general**, elige la carpeta de las canciones.
2. **Guardar cambios** y espera a que analice la biblioteca (abajo pone cuántos quedan).
3. En **Emisión**, pulsa **EMITIR**.

Después: jingles en la franja, el audio de cada hora en *Señales horarias*, los
bloques en *Publicidad / desconexión* y el servidor en *Icecast*.

## Categorías y relojes

En **Música** puedes dar a cada canción una categoría (*80s*, *90s*, *Éxitos*) y
un año. Un **reloj** es el orden de una hora: *80s, 90s, Éxitos, 80s…* Pon la
franja en orden **Reloj** y elige uno. En *Ajustes > Mezcla* se dice cuántos
minutos separan a un mismo artista y cuántas horas tarda en volver una canción.

Si una regla no se puede cumplir, suena lo que menos la incumple: nunca hay silencio.

## En directo

Cada franja tiene un **modo**:

- **Automático**: va sola y la hora cuadra.
- **Asistido**: va sola, pero con *Parar al acabar esta* (F9) se queda esperando
  para que hables. Con *Siguiente* (F8), sigue.
- **Manual**: al acabar cada canción espera a que pulses *Siguiente*.

Las señales, la publicidad, los eventos y los CUE salen a su hora en los tres.
Mientras espera hay silencio: usa manual o asistido solo si hay alguien delante.

**Peticiones.** En *Emisión*, **Meter una canción…** busca en la biblioteca o coge
cualquier audio del PC, y lo pone el siguiente, en cola o antes de otro. También
puedes arrastrar audios a la lista, y mover o quitar lo que falta por sonar. El
resto de la hora se recalcula. Si la petición no cabe antes de la señal o la
publicidad, no se corta: suena justo después.

## Eventos con margen

En **Eventos**, elige el audio o la carpeta y las horas (`9, 13, 17-20`). En
*Cuándo entra*:

- **Clavado a esa hora**: la música calla y suena en su minuto.
- **Con margen**: entra en el cambio de canción más cercano a su hora. No corta
  nada y la hora sigue cuadrando. El margen es de 5 minutos si no lo cambias.

## Pregrabar horas

**Archivo > Pregrabar horas a un fichero** hace en un minuto o dos por hora lo
que saldría al aire, a MP3, WAV o FLAC, en un fichero o en uno por hora, o como
programa `.gpa`. Se puede hacer emitiendo y no gasta la rotación de la emisora.

    "GIMEL Playout.exe" --prerecord D:\Radio\noche.mp3 --date 2027-01-05 --from-hour 20 --hours 2

## Un programa con tu voz

1. En la franja, pon una carpeta de **jingles de hablar** (los colchones sobre
   los que se habla) y cada cuántas canciones sale uno.
2. Pregraba las horas como **programa .gpa** (GIMEL Program Audio).
3. Ábrelo con doble clic: se abre en **GIMEL Producer**. Cada jingle de hablar es
   un momento. Pulsa espacio, habla cuando acabe la cuenta atrás y vuelve a pulsar
   espacio. Tu voz queda en su sitio y la música baja sola.
4. **Guarda**. También puedes exportarlo a MP3 o WAV.
5. En GIMEL Playout, pon la franja en orden **Programa pregrabado (.gpa)** y elige
   el fichero o su carpeta. Si hay varios, sale el que lleve la fecha del día en el
   nombre (`2027-01-05`) o, si no, el siguiente.

La publicidad y las señales paran el programa y luego sigue por donde iba. El
`.gpa` también puede llevar **sus propias desconexiones**: al emitirlo, sus CUE
salen en ese punto exacto.

**Desde otro PC.** En el Playout, activa *Ajustes > Programas desde otros equipos*. En
el PC del locutor, GIMEL Producer trae el programa, lo locutas y lo devuelves.

## Emitir en cadena

1. **Cabecera**: abre GIMEL CUE Server y ponle una contraseña. En el Playout,
   página **Cadena**, marca que es la cabecera y pon la dirección del servidor.
2. **Cada emisora**: abre GIMEL Nexus, escribe su nombre y elige cómo le llega la
   cadena: por el CUE Server (corte en la muestra exacta), por una entrada (línea,
   satélite, Dante Virtual Soundcard) o por un stream.

El corte es seco: una muestra es de la cadena y la siguiente, de la emisora.

Hay dos tipos de CUE:

- **Publicidad**: Nexus pone las cuñas locales lo que dure el CUE.
- **Programación local**: Nexus pone en el aire el GIMEL Playout de esa emisora,
  por el **enlace directo**. La cabecera dice a qué horas y cuánto dura.

Cada Nexus decide si obedece cada tipo. En un CUE local se eligen los
**destinos**: las emisoras conectadas, sus nombres o sus grupos, separados por
comas (`Madrid, Toledo, SUR`). Vacío o `ALL` son todas.

## Publicidad y campañas

Las cuñas de una pauta importada salen enteras, en orden y una vez cada una. Si
alguna no cabe, no se corta: avisa y queda apuntada. El certificado (*Registro >
Certificado de emisión*) separa los pases completos de los cortados y de los que
no cupieron.

Si no usas otro programa de tráfico, **GIMEL Traffic** reparte las campañas: por
anunciante, fechas, horas y pases al día, sin juntar en un bloque a dos del mismo
sector.

## Avisos

En **Ajustes > Avisos**, GIMEL te escribe por Telegram o por correo si hay
silencio, se cae Icecast o se para la emisión. El vigilante (*Ajustes >
Emisora*) lo vuelve a abrir si se cierra solo.

## Licencia

Software libre con licencia **GNU GPL, versión 3** (ver `LICENSE`).

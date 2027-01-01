<p align="center"><img src="recursos/gimel-256.png" width="128" alt="GIMEL"></p>

# GIMEL

Automatización de radio para Windows por **rotaciones horarias exactas**. Cada
hora se planifica entera: la señal horaria cae en punto, la publicidad en su
minuto y con su duración, y la música se elige y se cruza para que todo cuadre
sin cortes bruscos ni huecos.

*Full documentation in English: [README.md](README.md).*

## Instalar

Descarga `gimel-setup.exe` de la
[última versión](https://github.com/GimelBroadcast/gimel/releases/latest) y
ábrelo. No está firmado: si Windows avisa, *Más información > Ejecutar de todas
formas*. Si ya tienes GIMEL, lo actualiza sin tocar la configuración. Instala
dos programas: **GIMEL** y **GIMEL Locuciones**.

## Primeros pasos

1. En **Franjas > Programación general**, elige la carpeta de las canciones.
2. **Guardar cambios** y espera a que analice la biblioteca (abajo pone cuántos quedan).
3. En **Emisión**, pulsa **EMITIR**.

Después: jingles en la franja, el audio de cada hora en *Señales horarias*, los
bloques en *Publicidad / desconexión* y el servidor en *Icecast*.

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

    GIMEL.exe --pregrabar D:\Radio\noche.mp3 --fecha 2027-01-05 --desde-las 20 --horas 2

## Un programa con tu voz

1. En la franja, pon una carpeta de **jingles de hablar** (los colchones sobre
   los que se habla) y cada cuántas canciones sale uno.
2. Pregraba las horas como **programa .gpa** (GIMEL Program Audio).
3. Ábrelo en **GIMEL Locuciones**. Cada jingle de hablar es un momento. Pulsa
   espacio, habla cuando acabe la cuenta atrás y vuelve a pulsar espacio. Tu voz
   queda en su sitio y la música baja sola. Puedes repetirla, arrastrarla o
   cambiarle el volumen.
4. **Guarda**. También puedes exportarlo a MP3 o WAV.
5. En GIMEL, pon la franja en orden **Programa pregrabado (.gpa)** y elige el
   fichero o su carpeta. Si hay varios, sale el que lleve la fecha del día en el
   nombre (`2027-01-05`) o, si no, el siguiente.

La publicidad y las señales paran el programa y luego sigue por donde iba.

## Publicidad importada y certificado

Las cuñas de una pauta importada salen enteras, en orden y una vez cada una. Si
alguna no cabe, no se corta: avisa y queda apuntada. El certificado (*Registro >
Certificado de emisión*) separa los pases completos de los cortados y de los que
no cupieron.

## Licencia

Software libre con licencia **GNU GPL, versión 3** (ver `LICENSE`).

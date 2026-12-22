# AquaNivel - Proyecto Final

Sistema de monitoreo del nivel de agua de un depósito mediante Raspberry Pi, sensor ultrasónico KY-050, encoder KY-040 e interfaz gráfica desarrollada en Python.

## 1. Contenido del proyecto

- `proyFinal_Ferre.py`: Programa principal e interfaz gráfica.
- `aquanivel_core.py`: Funciones de cálculo del nivel y lógica de alarma.
- `Informe_AquaNivel.pdf`: Informe del proyecto.
- `evidencias/`: Fotografías del montaje y de la interfaz.

Durante la puesta en marcha se creó una carpeta para mantener juntos los archivos del programa. El archivo principal importa funciones desde aquanivel_core.py, por lo que los dos archivos deben quedar en la misma carpeta y conservar exactamente esos nombres.
├── proyFinal_Ferre.py      
├── aquanivel_core.py  

Para ejecutar el codigo con los sensores fisicos ingrese este cod en la terminal:
python3 /home/raspi/Documents/Miniproyecto2Ferreira/proyFinal_Ferre.py --hardware

## 2. Descripción del funcionamiento

El sistema mide la distancia entre el sensor ultrasónico y la superficie del agua. A partir de esta medición, calcula el porcentaje de llenado del depósito según las dimensiones configuradas.

El encoder permite ajustar el umbral de activación de la alarma. Cuando el nivel alcanza dicho valor, la interfaz muestra una alerta y se activa el buzzer.

La aplicación también permite visualizar el nivel de agua, la distancia medida y un registro de eventos que puede exportarse en formato CSV.

## 3. Componentes utilizados

- Raspberry Pi.
- Sensor ultrasónico KY-050.
- Encoder rotatorio KY-040.
- Buzzer.
- Interfaz gráfica desarrollada en Python con PyQt6.

## 4. Pruebas realizadas

Se desarrollaron siete pruebas automáticas para verificar los cálculos del nivel de agua, los límites de medición, la calibración y el funcionamiento de la alarma.

Además, se realizaron pruebas físicas del prototipo para comprobar la lectura del sensor ultrasónico, el ajuste del umbral mediante el encoder y la activación del buzzer.

## 5. Limitaciones

- El porcentaje mostrado representa una estimación de la altura del agua.
- Las mediciones pueden verse afectadas por las condiciones de la superficie del agua y la orientación del sensor.
- El sistema genera alertas, pero no controla automáticamente el llenado ni el vaciado del depósito.
- Para un uso permanente se requiere proteger los componentes electrónicos de la humedad y las salpicaduras.
- 
- ## 6. Video demostrativo

En el siguiente enlace se puede visualizar el funcionamiento
del prototipo AquaNivel implementado en Raspberry Pi.
https://youtu.be/R3g-GDWNlvk

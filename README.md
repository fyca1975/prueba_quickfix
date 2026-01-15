
El presente documento aborda la necesidad de implementar un FIX Gateway o Adaptador de Protocolo para la conexión con el servicio Drop Copy del Banco de la República (SEN). El requerimiento fundamental es establecer una conexión estándar bajo el protocolo FIX 4.2 sobre TCP/IP para la recepción en tiempo real de reportes de ejecución (Execution Reports) y actualizaciones de estado de órdenes.1. Análisis de Requisitos y Protocolo
Protocolo Base: Se empleará el estándar Financial Information eXchange (FIX) versión 4.2, el cual exige una gestión de sesión rigurosa y un manejo preciso de la sintaxis del mensaje.
Rol del Sistema: La implementación debe operar como un FIX Initiator, es decir, el cliente que origina la conexión TCP.
Capa de Transporte: La conexión TCP/IP requiere obligatoriamente el establecimiento previo de un túnel VPN (Pulse Secure).
Manejo de Sesión: Es imprescindible mantener la integridad de los números de secuencia (MsgSeqNum). Un reinicio del sistema sin la debida persistencia de la sesión obligará a la emisión de una Resend Request masiva, afectando la continuidad operativa.
Mensaje Principal: El mensaje de negocio crucial a capturar es el Execution Report (MsgType=8).
2. Propuesta de Arquitectura: "Decoupled FIX Gateway"

Se recomienda adoptar un patrón de Middleware de Adaptación para desacoplar el sistema de negocio final de la infraestructura del Banco.

Esquema del Flujo de Datos:

[Banco de la República (Drop Copy)] <---FIX 4.2---> [Servidor Intermedio (FIX Engine)] <---Protocolo Interno---> [Servidor de Consumo Final]Componentes del Servidor Intermedio (Gateway):
Capa de Acceso a Red (VPN): El entorno de ejecución (máquina virtual o contenedor) debe garantizar la operatividad del cliente Pulse Secure o una configuración VPN Site-to-Site hacia la red SEBRA.
Motor FIX (FIX Engine): Se desaconseja la implementación de un parser FIX nativo. Se debe utilizar una librería FIX probada y estandarizada que maneje automáticamente los delimitadores SOH (\x01), cálculos de checksum y la lógica de retransmisión.
Persistencia de Sesión: Es mandatorio contar con un mecanismo de almacenamiento (FileStore o Base de Datos) para persistir los SeqNum de entrada y salida, asegurando la recuperabilidad de la sesión.
Normalizador de Mensajes: Transformación de la estructura FIX (pares tag=value) a un formato interno estandarizado (e.g., JSON, Protocol Buffers, Avro).
Capa de Transporte de Salida: Utilización de una cola de mensajería asíncrona o una API interna para la distribución de los datos al servidor de consumo.
3. Recomendación de Stack Tecnológico

Se priorizan herramientas reconocidas por su rendimiento y robustez en entornos financieros de baja latencia:
Opción A: Java / Kotlin (Estándar de la Industria)
Librería: QuickFIX/J. Es la implementación open-source de referencia.
Ventajas: Robustez, manejo nativo de concurrencia y completo soporte a la especificación FIX 4.2.
Despliegue: Se puede integrar QuickFIX/J en una aplicación Spring Boot para facilitar la exposición de mensajes o su publicación en plataformas como Kafka o RabbitMQ.
Opción B: Go (Golang) (Alto Rendimiento)
Librería: QuickFIX/Go.
Ventajas: Generación de binarios autónomos, eficiencia en el consumo de memoria y concurrencia superior mediante goroutines, ideal para el procesamiento de flujos de alta frecuencia.
Opción C: Python (Rápido desarrollo)
Solo si el volumen de mensajes no es de "High Frequency Trading" (HFT).
Librería: QuickFIX (bindings de C++) o simplefix (no recomendado para producción seria).
Ventaja: Desarrollo muy rápido.

4. Directrices de Implementación (Utilizando QuickFIX)

El Motor FIX gestionará automáticamente la lógica de la sesión (logon, heartbeats, resend requests).Paso 1: Configuración de la Sesión (SessionSettings)

Se requiere un archivo de configuración (quickfix.cfg) siguiendo los parámetros suministrados:
[DEFAULT]
ConnectionType=initiator
ReconnectInterval=60
FileStorePath=./store
FileLogPath=./log
StartTime=00:00:00
EndTime=00:00:00
UseDataDictionary=Y
DataDictionary=FIX42.xml ; Diccionario FIX 4.2 requerido
SocketConnectHost=10.30.13.251 ; IP de Pruebas
SocketConnectPort=5003       ; Puerto

[SESSION]
BeginString=FIX.4.2          
SenderCompID=TU_ID_BANCO     ; Identificador proporcionado por el Banco
TargetCompID=ID_DEL_SEN      ; Identificador del SEN
HeartBtInt=30                ; Intervalo de Heartbeat (5 a 120 segundos)
Paso 2: Implementación de la Lógica de Negocio (Application Callback)

El código debe implementar o extender la interfaz Application de QuickFIX. El método clave para el procesamiento de mensajes de negocio es fromApp.

Lógica de Procesamiento en fromApp (Pseudocódigo):
Identificación: Recuperar el campo MsgType.
Filtro: Si MsgType es "8" (ExecutionReport), se procede a la extracción de datos.
Extracción: Obtener los campos de interés (ejemplo: OrderID (Tag 37), LastPx (Tag 31), Symbol (Tag 55)).
Normalización: Mapear los campos FIX a un objeto o estructura de datos interna (e.g., JSON).
Despacho: Enviar el objeto normalizado al sistema de distribución de salida (cola de mensajería).
Paso 3: Estrategia de Despacho Asíncrono

Para prevenir el bloqueo del hilo del FIX Engine (lo que causaría fallas en el envío de Heartbeats y desconexiones), no se deben realizar llamadas HTTP síncronas de alto costo computacional dentro del callback fromApp.
Arquitectura Recomendada: El FIX Engine debe publicar el mensaje en una cola de memoria interna o un topic local. Un Worker Thread independiente tomará estos mensajes y los despachará de forma asíncrona a la capa de mensajería (RabbitMQ / Kafka) para el consumo por el Servidor Final.
5. Consideraciones Operativas Críticas
Secuencialidad y Tolerancia a Fallos: La gestión de la recuperación de mensajes (Resend Request) es automática en QuickFIX, siempre y cuando los archivos de sesión persistan. La carpeta definida en FileStorePath no debe ser eliminada entre reinicios.
Sincronización Horaria: El sistema opera en UTC. Se requiere que el servidor esté sincronizado con un servicio NTP y que se manejen correctamente las conversiones de huso horario si la aplicación final lo requiere.
Monitorización de Heartbeats: El parámetro HeartBtInt (Tag 108) debe ser monitoreado. Un fallo en el envío de un Heartbeat dentro del intervalo acordado resultará en la desconexión inmediata por parte del Banco.
Infraestructura de Conectividad: La necesidad del cliente VPN "Pulse Secure" implica el despliegue del Gateway en una infraestructura (VM o contenedor Docker con capacidades de VPN) que pueda establecer la conexión de seguridad antes de iniciar la aplicación FIX.
Conclusión para la Dirección Arquitectónica

La solución más robusta y de grado institucional consiste en implementar un servicio desacoplado utilizando la librería QuickFIX (preferentemente en Java o Go), configurado como Initiator persistente. La función clave del Gateway es recibir, normalizar el Execution Report y despacharlo de manera asíncrona a una plataforma de mensajería persistente (e.g., Kafka), permitiendo al sistema de negocio final consumir los datos a un ritmo controlado y seguro.



1. Arquitectura de Solución en Windows, con python
Para un entorno Windows, la arquitectura debe contemplar que el proceso de conexión no muera si se cierra la sesión de usuario y debe convivir con el cliente VPN Pulse Secure.
Flujo de Datos:
[Banco de la República] <--(VPN Pulse Secure)--> [Windows Server: Tu Servicio Python] <--(Cola/API)--> [Servidor Destino]
Componentes Clave:
Capa de Red (Pulse Secure): El documento indica explícitamente el uso del agente Pulse Secure para establecer el túnel seguro hacia la IP 10.30.13.251 (Pruebas) en el puerto 5003222. Este cliente debe estar corriendo y conectado antes de que tu script de Python intente conectar.


Motor FIX (Python Service): Tu aplicación Python actuará como Initiator (Iniciador).
Persistencia (FileStore): Windows maneja bloqueos de archivos de forma distinta a Linux. Necesitamos una ruta segura y con permisos de escritura para guardar los *.seq (archivos de secuencia) y asegurar que no se pierda la continuidad de los mensajes3333.


Gestor de Servicio (Windows Service): El script no debe correr en una consola CMD manual. Debe ser un Servicio de Windows para arrancar automáticamente tras un reinicio.
2. Librerías Requeridas (El "Stack" Python)
Para nivel Enterprise y Financiero, no uses librerías puras de Python básicas (como simplefix) para la gestión de sesión, ya que fallan en manejar la complejidad de retransmisiones y gaps de secuencia.
Motor FIX Principal: quickfix (Python Binding)
Por qué: Es un wrapper sobre el motor C++ de QuickFIX. Te da la velocidad de C++ con la facilidad de Python. Maneja automáticamente: Logons, Heartbeats, Sequence Numbers, Resend Requests y Checksums444444444.


Instalación en Windows: pip install quickfix (suele requerir compiladores C++ visual studio instalados, o buscar un .whl precompilado).
Gestión de Servicio Windows: pywin32
Por qué: Permite convertir tu script Python en un servicio nativo de Windows que se puede iniciar/parar desde services.msc.
Transporte al otro servidor: pika (RabbitMQ) o requests (HTTP)
Recomendación: Usa pika para enviar los mensajes a una cola RabbitMQ. Esto desacopla la recepción (crítica y rápida) del procesamiento (lento). Si usas HTTP directo (requests), un retraso en el servidor destino podría bloquear el Heartbeat del FIX y causar desconexión por parte del Banco5.


Logging: logging (Nativo)
Configura RotatingFileHandler para no llenar el disco del servidor Windows.
3. Controles Necesarios para "La Mejor Gestión Posible"
El documento especifica controles estrictos. Aquí te digo cómo implementarlos en Python:
A. Control de Sesión y Secuencia (Crítico)
El documento advierte: "Si se recibe un mensaje con un número de secuencia inferior al esperado... el servidor cerrará la sesión"6.

Solución: Configura QuickFIX para usar FileStore.
Configuración (settings.cfg):
Ini, TOML
[DEFAULT]
ConnectionType=initiator
FileStorePath=C:\DropCopy\store  ; Ruta absoluta en Windows
FileLogPath=C:\DropCopy\log
StartTime=00:00:00
EndTime=00:00:00
UseDataDictionary=Y
DataDictionary=C:\DropCopy\FIX42.xml ; Imprescindible para validar tags
ResetOnLogon=N   ; ¡IMPORTANTE! N para mantener secuencia tras reinicio
ResetOnLogout=N


B. Control de "Heartbeats" (Latidos)
El Banco desconecta si no hay tráfico en HeartBtInt + 1 segundos7.

Solución: Configura HeartBtInt=30 en el archivo .cfg. QuickFIX enviará automáticamente el MsgType=0 (Heartbeat) si no hay tráfico. Tu código Python no tiene que hacer nada manual aquí, siempre y cuando no bloquees el hilo principal.
C. Control de Integridad de Datos
El Banco usa un Checksum (Tag 10) calculado con módulo 2568888.

Solución: La librería quickfix valida esto antes de pasar el mensaje a tu código. Si el checksum falla, la librería descarta el mensaje y pide retransmisión automáticamente. Tú solo recibes mensajes "limpios".
D. Control de Tiempos y Zonas Horarias
Los mensajes vienen con SendingTime (Tag 52) en UTC9999.

Solución: En tu código Python, usa datetime con timezone.utc.
Python
from datetime import datetime, timezone
# Al procesar, convierte a hora local de Colombia si es necesario para logs


E. Manejo de Caídas y Recuperación (Gap Fill)
Si se cae la VPN y vuelves, el Banco enviará mensajes con PossDupFlag=Y (Posible Duplicado)10101010.

Lógica Python: Debes verificar el tag 43 (PossDupFlag). Si ya procesaste esa orden (verificando el ExecID en tu base de datos), ignóralo para no duplicar operaciones en tu "otro servidor".



Resumen de Recomendaciones para Windows
VPN Automática: Asegúrate de que Pulse Secure tenga guardadas las credenciales y esté configurado para conectar al inicio de Windows, o necesitarás intervención manual tras cada reinicio de servidor.
Firewall de Windows: Permite la salida TCP por el puerto local que asigne el sistema hacia la IP 10.30.13.251:500311.


Diccionario FIX: Necesitas descargar el archivo XML estándar de FIX 4.2 y colocarlo en la ruta definida en DataDictionary del config. El PDF menciona campos custom (como el tag 851 LastLiquidityInd o 8015 OrderAttributeType)12121212, así que deberás editar ese XML para agregar estos tags "custom" del Banco, o QuickFIX rechazará los mensajes por "Tag no válido".



# 🌿 Curandero

**El agente de auto-reparación que demuestra cada arreglo.**

Curandero vigila tus contenedores en Docker y Kubernetes. Cuando algo falla, sigue este ciclo:
**detecta → diagnostica → actúa → verifica → si no funcionó, deshace → deja un recibo a prueba de alteraciones.**

- **Verificación real:** un arreglo solo cuenta si el servicio queda sano en *N* revisiones seguidas. Si no, lo deshace solo y vuelve a planear usando ese fallo como evidencia.
- **Sabe cuándo NO actuar:** si la base de datos está caída, no reinicia tu servicio a lo loco; avisa a un humano.
- **Prueba tus políticas en CI:** `curandero simulate` corre escenarios de falla con la respuesta correcta conocida, antes de tocar producción.
- **Recibos encadenados con SHA-256** y postmortems automáticos en Markdown.
- **El LLM es opcional** y nunca tiene las llaves: solo ordena hipótesis de un catálogo cerrado, validado y limitado por la política.
- **Cero dependencias:** Python 3.11+ y nada más.

```bash
pip install git+https://github.com/aureolesobregonsantiago-eng/curandero
curandero demo
```

Toda la documentación está en el [README en inglés](README.md).

Creado por **Santiago Aureoles Obregón** (Ciudad de México). Licencia MIT.

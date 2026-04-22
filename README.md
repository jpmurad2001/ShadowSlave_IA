# 🌒 Shadow Slave — Autonomous Art Direction Pipeline

[Português](#português) | [English](#english)

---

<a name="português"></a>
## 🇧🇷 Português

### 📖 Visão Geral
Este projeto é um pipeline autônomo de direção de arte projetado para a web novel **"Shadow Slave"**. Ele automatiza a criação de ilustrações para cada capítulo, garantindo consistência visual e fidelidade narrativa através de Inteligência Artificial.

O sistema atua como um "Diretor de Arte Virtual", lendo o texto original, identificando cenas dramáticas e personagens, e coordenando a geração de imagens de alta qualidade.

### ✨ Funcionalidades Principais
*   **🧠 IA Art Director (Ollama/Llama 3.1):** Analisa o texto do capítulo para extrair descrições de cenários, ações e personagens presentes.
*   **🎨 Renderização Avançada (ComfyUI):** Integração direta com workflows do ComfyUI para geração de arte grimdark/dark fantasy altamente detalhada.
*   **📚 Bíblia de Personagens:** Mantém um registro (JSON) de características físicas e equipamentos dos personagens para garantir consistência visual entre diferentes capítulos.
*   **🧹 Gestão Estrita de VRAM:** Descarrega modelos de linguagem (Ollama) antes de iniciar a geração de imagem (Stable Diffusion), permitindo a execução em hardware de consumo.
*   **📄 Parsing de PDF:** Extração automática de capítulos e títulos diretamente de arquivos PDF.

### 🚀 Como Usar
1.  Certifique-se de que o **Ollama** (com o modelo `llama3.1`) e o **ComfyUI** estejam rodando.
2.  Coloque seus arquivos PDF na pasta `/Volumes`.
3.  Instale as dependências:
    ```bash
    pip install -r requirements.txt
    ```
4.  Execute o pipeline:
    ```bash
    python pipeline.py
    ```

---

<a name="english"></a>
## 🇺🇸 English

### 📖 Overview
This project is an autonomous art direction pipeline designed for the web novel **"Shadow Slave"**. It automates the creation of illustrations for each chapter, ensuring visual consistency and narrative fidelity through Artificial Intelligence.

The system acts as a "Virtual Art Director," reading the original text, identifying dramatic scenes and characters, and coordinating the generation of high-quality images.

### ✨ Key Features
*   **🧠 AI Art Director (Ollama/Llama 3.1):** Analyzes chapter text to extract descriptions of settings, actions, and present characters.
*   **🎨 Advanced Rendering (ComfyUI):** Direct integration with ComfyUI workflows for generating highly detailed grimdark/dark fantasy art.
*   **📚 Character Bible:** Maintains a record (JSON) of physical traits and equipment for characters to ensure visual consistency across different chapters.
*   **🧹 Strict VRAM Management:** Unloads language models (Ollama) before starting image generation (Stable Diffusion), enabling execution on consumer hardware.
*   **📄 PDF Parsing:** Automatic extraction of chapters and titles directly from PDF files.

### 🚀 Usage
1.  Ensure **Ollama** (with `llama3.1` model) and **ComfyUI** are running.
2.  Place your PDF files in the `/Volumes` folder.
3.  Install dependencies:
    ```bash
    pip install -r requirements.txt
    ```
4.  Run the pipeline:
    ```bash
    python pipeline.py
    ```

---

### ⚠️ Limitações / Limitations
*   Requer Ollama e ComfyUI configurados localmente. / Requires Ollama and ComfyUI configured locally.
*   Depende da estrutura específica de PDFs da novel. / Depends on the specific PDF structure of the novel.

### 📄 Licença / License
Este projeto é para fins educacionais e de fã. / This project is for educational and fan purposes.
"Shadow Slave" é propriedade de seu autor original. / "Shadow Slave" is the property of its original author.

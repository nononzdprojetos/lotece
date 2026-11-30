# Estatísticas das Loterias — publicação no GitHub

Este pacote publica um site com as estatísticas da **Lotofácil, Quina, Dia de Sorte e Loteria dos Sonhos (LOTECE)**. O GitHub busca os resultados sozinho, de 2 em 2 horas, e atualiza o site. Quem for usar só precisa abrir o link, sem conta e sem instalar nada.

Você faz a configuração **uma única vez**. Leva uns 15 a 20 minutos.

> O GitHub está em inglês, então deixei os nomes dos botões em inglês, com a tradução.

---

## Passo 1 — Criar o repositório

1. Entre em https://github.com e faça login.
2. Clique no **+** no canto superior direito e em **New repository** (novo repositório).
3. Em **Repository name**, escreva `loterias`. Esse nome vai aparecer no endereço do site.
4. Marque **Public** (público). No plano gratuito, o site só funciona assim.
5. **Não** marque nenhuma das opções de "Add a README" etc.
6. Clique em **Create repository**.

## Passo 2 — Enviar os arquivos

1. Abra o `.zip` deste pacote no computador e extraia tudo.
2. Na página do repositório recém-criado, clique em **uploading an existing file** (o link aparece no meio da tela).
3. Arraste para a página **o conteúdo da pasta `loterias`**: as pastas `.github`, `scripts`, `docs` e os arquivos soltos. Não arraste a pasta `loterias` em si.
4. Role até o fim e clique em **Commit changes** (confirmar).

**Confira:** na lista de arquivos do repositório devem aparecer `.github`, `docs` e `scripts`.

### Se a pasta `.github` não aparecer
Alguns computadores escondem pastas que começam com ponto, e o envio as ignora. Nesse caso:
1. No repositório, clique em **Add file → Create new file**.
2. No campo do nome, digite exatamente: `.github/workflows/atualizar.yml`. Ao digitar as barras, o GitHub cria as pastas sozinho.
3. Abra o arquivo `workflow-atualizar.yml` deste pacote, copie todo o conteúdo e cole na caixa grande.
4. Clique em **Commit changes**.

## Passo 3 — Ligar a publicação do site

1. No repositório, clique em **Settings** (configurações), a aba com a engrenagem.
2. No menu da esquerda, clique em **Pages**.
3. Em **Build and deployment → Source**, escolha **GitHub Actions**.

## Passo 4 — Rodar pela primeira vez

1. Clique na aba **Actions**.
2. Se aparecer um aviso, clique no botão verde **I understand my workflows, go ahead and enable them**.
3. No menu da esquerda, clique em **Atualizar estatísticas**.
4. Clique em **Run workflow** (botão à direita) e de novo em **Run workflow** (botão verde).
5. Espere. Na **primeira vez** demora de 5 a 15 minutos, porque baixa 300 concursos de cada jogo. Depois, cada atualização leva poucos minutos.
6. Quando ficar com um **✔ verde**, o site está no ar.

## Passo 5 — Pegar o link

O endereço é:

```
https://SEU-USUARIO.github.io/loterias/
```

(troque `SEU-USUARIO` pelo seu nome de usuário do GitHub). Também aparece em **Settings → Pages** e na página da execução, no bloco **publicar**.

**Para usar no celular como se fosse um app:**
- **Android (Chrome):** abra o link, toque nos três pontinhos ⋮ e em **Adicionar à tela inicial**.
- **iPhone (Safari):** toque em **Compartilhar** e em **Adicionar à Tela de Início**.

Mande o link para quem quiser, por WhatsApp por exemplo.

---

## Se algo der errado

**A execução ficou com ✖ vermelho.** Clique na execução e olhe o bloco **publicar**. A mensagem diz qual jogo não atualizou. As causas mais comuns:
- **O site da Caixa ou da LOTECE recusou o acesso vindo do GitHub.** Alguns sites bloqueiam servidores de nuvem. Se acontecer, me avise. A alternativa é rodar o script no seu computador e subir o relatório na mão.
- **Só a LOTECE falhou ou saiu com data e extração trocadas.** Abra `.github/workflows/atualizar.yml`, clique no lápis (editar) e, na linha que roda `lotece_stats.py`, acrescente `--rotulo-depois` antes do `||`. Confirme em **Commit changes** e rode de novo.

**O site mostra "404".** Quase sempre é o Passo 3 (Source precisa estar em **GitHub Actions**) ou o Passo 4 (ainda não terminou a primeira execução).

## Manutenção

- **Atualização automática:** a cada 2 horas. O horário do GitHub pode atrasar alguns minutos. Para mudar, edite a linha `cron` em `atualizar.yml`. A hora lá é UTC; Brasília é 3 horas a menos.
- **Quantidade de concursos:** o padrão é 300. Para mudar, acrescente `--n 500` (por exemplo) na linha do jogo no `atualizar.yml`.
- **Se parar de atualizar:** o GitHub pode pausar tarefas agendadas depois de cerca de 60 dias sem atividade no repositório. Entre na aba **Actions** e, se houver um aviso de que está desativado, clique para reativar. O repositório ganha atividade sempre que há resultados novos, o que ajuda a evitar isso.
- **Privacidade:** o site e o repositório são públicos. Só contêm estatísticas de resultados já públicos.

---

*As loterias são jogos de azar: cada sorteio é independente e estas estatísticas descrevem o passado, não preveem resultados futuros. Este site não é oficial e não tem vínculo com a Caixa nem com a LOTECE.*

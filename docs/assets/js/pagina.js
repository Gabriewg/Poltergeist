/* ==========================================================================
   Poltergeist — página inicial
   Sem dependências: menu, topo, perguntas frequentes, release mais recente e
   a revelação suave das seções. O texto da página funciona sem JavaScript.
   SPDX-License-Identifier: AGPL-3.0-or-later
   ========================================================================== */

(function () {
  "use strict";

  var $ = function (seletor, raiz) {
    return (raiz || document).querySelector(seletor);
  };
  var $$ = function (seletor, raiz) {
    return Array.prototype.slice.call((raiz || document).querySelectorAll(seletor));
  };

  /* ------------------------------------------------------------ ano ---- */

  var ano = $("[data-ano]");
  if (ano) ano.textContent = String(new Date().getFullYear());

  /* ----------------------------------------------------------- menu ---- */

  var menu = $("#menu");
  var menuBtn = $(".menu-btn");

  function fecharMenu() {
    if (!menu || !menuBtn) return;
    menu.classList.remove("aberto");
    menuBtn.setAttribute("aria-expanded", "false");
    menuBtn.setAttribute("aria-label", "Abrir menu");
  }

  if (menu && menuBtn) {
    menuBtn.addEventListener("click", function () {
      var aberto = menu.classList.toggle("aberto");
      menuBtn.setAttribute("aria-expanded", String(aberto));
      menuBtn.setAttribute("aria-label", aberto ? "Fechar menu" : "Abrir menu");
    });

    menu.addEventListener("click", function (evento) {
      if (evento.target.closest("a")) fecharMenu();
    });

    document.addEventListener("keydown", function (evento) {
      if (evento.key === "Escape") fecharMenu();
    });

    document.addEventListener("click", function (evento) {
      if (!menu.classList.contains("aberto")) return;
      if (menu.contains(evento.target) || menuBtn.contains(evento.target)) return;
      fecharMenu();
    });
  }

  /* --------------------------------------------------------- topo ------ */

  var topo = $("[data-topo]");
  if (topo) {
    var aoRolar = function () {
      topo.classList.toggle("topo--rolado", window.scrollY > 8);
    };
    window.addEventListener("scroll", aoRolar, { passive: true });
    aoRolar();
  }

  /* ------------------------------------------- release mais recente ---- */

  var REPO = "Gabriewg/Poltergeist";
  var API = "https://api.github.com/repos/" + REPO + "/releases/latest";
  var CACHE_KEY = "poltergeist:release:v2";
  var CACHE_MS = 2 * 60 * 60 * 1000;

  var linkApk = $("[data-apk]");
  var linkApkSha = $("[data-apk-sha]");
  var linkExe = $("[data-exe]");
  var linkExeSha = $("[data-exe-sha]");
  var tamanhoApk = $("[data-apk-tamanho]");
  var tamanhoExe = $("[data-exe-tamanho]");
  var rotuloVersao = $("[data-versao]");

  function formatarTamanho(bytes) {
    if (!bytes || bytes < 1024) return "";
    return (bytes / (1024 * 1024)).toFixed(1).replace(".", ",") + " MB";
  }

  function mostrarVersao(tag) {
    if (!rotuloVersao || !tag) return;
    rotuloVersao.textContent = "Versão mais recente: ";
    var forte = document.createElement("strong");
    forte.textContent = tag;
    rotuloVersao.appendChild(forte);
  }

  function aplicarRelease(dados) {
    if (!dados) return;

    if (dados.exe && linkExe) {
      linkExe.href = dados.exe.url;
      if (tamanhoExe) tamanhoExe.textContent = formatarTamanho(dados.exe.size);
    }
    if (dados.exeSha && linkExeSha) linkExeSha.href = dados.exeSha;

    if (dados.apk && linkApk) {
      linkApk.href = dados.apk.url;
      linkApk.setAttribute("download", "");
      if (tamanhoApk) tamanhoApk.textContent = formatarTamanho(dados.apk.size);
    }
    if (dados.apkSha && linkApkSha) linkApkSha.href = dados.apkSha;

    mostrarVersao(dados.tag);
  }

  function extrairRelease(release) {
    var assets = release.assets || [];
    var exe = assets.find(function (a) { return a.name === "Poltergeist.exe"; });
    var exeSha = assets.find(function (a) { return a.name === "Poltergeist.exe.sha256"; });
    var apk = assets.find(function (a) { return /^Poltergeist-.*\.apk$/i.test(a.name); });
    var apkSha = apk && assets.find(function (a) { return a.name === apk.name + ".sha256"; });

    return {
      tag: release.tag_name,
      exe: exe ? { url: exe.browser_download_url, size: exe.size } : null,
      exeSha: exeSha ? exeSha.browser_download_url : null,
      apk: apk ? { url: apk.browser_download_url, size: apk.size } : null,
      apkSha: apkSha ? apkSha.browser_download_url : null
    };
  }

  function lerCache() {
    try {
      var bruto = window.localStorage.getItem(CACHE_KEY);
      if (!bruto) return null;
      var cache = JSON.parse(bruto);
      if (!cache || !cache.t || Date.now() - cache.t > CACHE_MS) return null;
      return cache.dados;
    } catch (erro) {
      return null;
    }
  }

  function gravarCache(dados) {
    try {
      window.localStorage.setItem(CACHE_KEY, JSON.stringify({ t: Date.now(), dados: dados }));
    } catch (erro) {
      // Modo privado ou storage bloqueado: segue sem cache.
    }
  }

  if (linkApk || linkExe || rotuloVersao) {
    var emCache = lerCache();
    if (emCache) {
      aplicarRelease(emCache);
    } else {
      fetch(API, { headers: { Accept: "application/vnd.github+json" } })
        .then(function (resposta) {
          if (!resposta.ok) throw new Error("HTTP " + resposta.status);
          return resposta.json();
        })
        .then(function (release) {
          var dados = extrairRelease(release);
          aplicarRelease(dados);
          gravarCache(dados);
        })
        .catch(function () {
          // Sem rede ou limite da API: os links padrão (release "latest" e a
          // página de releases) continuam funcionando.
        });
    }
  }

  /* ------------------------------------------------ perguntas frequentes -- */

  var faq = $(".faq");
  if (faq) {
    var detalhes = $$("details", faq);

    var abrirDetalhe = function (detalhe) {
      if (!detalhe) return;
      detalhes.forEach(function (outro) {
        if (outro !== detalhe && outro.open) outro.open = false;
      });
      detalhe.open = true;
    };

    detalhes.forEach(function (detalhe) {
      detalhe.addEventListener("toggle", function () {
        if (detalhe.open) abrirDetalhe(detalhe);
      });
    });

    // Um endereço como #faq-tailscale abre a pergunta e rola até ela.
    var abrirDoEndereco = function () {
      var id = window.location.hash.slice(1);
      if (!id) return;
      var alvo;
      try {
        alvo = document.getElementById(decodeURIComponent(id));
      } catch (erro) {
        alvo = document.getElementById(id);
      }
      if (!alvo || !alvo.closest) return;
      var detalhe = alvo.closest("details");
      if (!detalhe || !faq.contains(detalhe)) return;
      var estavaFechado = !detalhe.open;
      abrirDetalhe(detalhe);
      if (estavaFechado) alvo.scrollIntoView({ block: "start" });
    };
    window.addEventListener("hashchange", abrirDoEndereco);
    abrirDoEndereco();
  }

  /* --------------------------------------------------- revelar ao rolar -- */

  var alvos = $$(".revelar");
  var semMovimento = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  if ("IntersectionObserver" in window && !semMovimento) {
    var observador = new IntersectionObserver(function (entradas) {
      entradas.forEach(function (entrada) {
        if (!entrada.isIntersecting) return;
        entrada.target.classList.add("visivel");
        observador.unobserve(entrada.target);
      });
    }, { rootMargin: "0px 0px -8% 0px", threshold: 0.05 });

    alvos.forEach(function (alvo) { observador.observe(alvo); });
  } else {
    alvos.forEach(function (alvo) { alvo.classList.add("visivel"); });
  }
})();

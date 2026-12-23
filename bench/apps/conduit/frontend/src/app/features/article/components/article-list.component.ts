import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  EventEmitter,
  inject,
  Input,
  OnChanges,
  Output,
  signal,
  SimpleChanges,
} from '@angular/core';
import { ArticlesService } from '../services/articles.service';
import { ArticleListConfig } from '../models/article-list-config.model';
import { Article } from '../models/article.model';
import { ArticlePreviewComponent } from './article-preview.component';
import { NgClass } from '@angular/common';
import { Router, RouterLink } from '@angular/router';
import { LoadingState } from '../../../core/models/loading-state.model';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { benchFlag } from '../../../bench/flags';

@Component({
  selector: 'app-article-list',
  template: `
    @if (loading() === LoadingState.LOADING) {
      <div class="article-preview">Loading articles...</div>
    }

    @if (loading() === LoadingState.LOADED) {
      @if (pagesAboveArticles) {
        <nav>
          <ul class="pagination">
            @for (pageNumber of totalPages(); track pageNumber) {
              <li class="page-item" [ngClass]="{ active: pageNumber === page() }">
                <a
                  class="page-link"
                  [href]="pageAddress(pageNumber)"
                  (click)="$event.preventDefault(); setPageTo(pageNumber)"
                >
                  {{ pageNumber }}
                </a>
              </li>
            }
          </ul>
        </nav>
      }

      @for (article of results(); track article.slug) {
        <app-article-preview [articleInput]="article" [style]="$last && page() > 1 ? lastArticleStyle : null" />
      } @empty {
        <div class="article-preview empty-feed-message">
          @if (isFollowingFeed) {
            Your feed is empty. Follow some users to see their articles here, or check out the
            <a routerLink="/">Global Feed</a>!
          } @else {
            No articles are here... yet.
          }
        </div>
      }

      @if (!pagesAboveArticles) {
        <nav>
          <ul class="pagination">
            @for (pageNumber of totalPages(); track pageNumber) {
              <li class="page-item" [ngClass]="{ active: pageNumber === page() }">
                <button class="page-link" (click)="setPageTo(pageNumber)">
                  {{ pageNumber }}
                </button>
              </li>
            }
          </ul>
        </nav>
      }
    }
  `,
  imports: [ArticlePreviewComponent, NgClass, RouterLink],
  styles: `
    .page-link {
      cursor: pointer;
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ArticleListComponent implements OnChanges {
  query!: ArticleListConfig;
  results = signal<Article[]>([]);
  page = signal(1);
  totalPages = signal<number[]>([]);
  loading = signal(LoadingState.NOT_LOADED);
  LoadingState = LoadingState;
  destroyRef = inject(DestroyRef);
  private readonly router = inject(Router);

  // conduit-bug-014 (ADR-0022 flag): from page 2 on, the last article is stretched down to fill
  // a short page, opaque and above the page buttons, so it covers them (they stay in the DOM).
  readonly lastArticleStyle = benchFlag('y2i4')
    ? 'display: block; position: relative; z-index: 3; margin-bottom: -4rem; padding-bottom: 4rem; background: #fff;'
    : null;
  // conduit-benign-005 (ADR-0022 flag): the page buttons move above the articles and become links.
  readonly pagesAboveArticles = benchFlag('tc3j');

  @Input() limit!: number;
  @Input() config!: ArticleListConfig;
  @Input() currentPage = 1;
  @Input() isFollowingFeed = false;
  @Output() pageChange = new EventEmitter<number>();

  ngOnChanges(changes: SimpleChanges): void {
    const configChange = changes['config'];
    const pageChange = changes['currentPage'];

    if (configChange?.currentValue) {
      this.query = configChange.currentValue;
      // Only reset page if currentPage wasn't also provided in this change
      if (!pageChange?.currentValue) {
        this.page.set(1);
      }
    }

    if (pageChange?.currentValue) {
      this.page.set(pageChange.currentValue);
    }

    // Run query if we have a config and either config or page changed
    if (this.query && (configChange || pageChange)) {
      this.runQuery();
    }
  }

  constructor(private articlesService: ArticlesService) {}

  setPageTo(pageNumber: number) {
    if (pageNumber !== this.page()) {
      this.page.set(pageNumber);
      this.pageChange.emit(pageNumber);
      this.runQuery();
    }
  }

  /** The current address, at another page of the list. */
  pageAddress(pageNumber: number): string {
    const queryParams = { page: pageNumber > 1 ? pageNumber : null };
    return this.router.createUrlTree([], { queryParams, queryParamsHandling: 'merge' }).toString();
  }

  runQuery() {
    this.loading.set(LoadingState.LOADING);
    this.results.set([]);

    // Create limit and offset filter (if necessary)
    if (this.limit) {
      this.query.filters.limit = this.limit;
      this.query.filters.offset = this.limit * (this.page() - 1);
    }

    this.articlesService
      .query(this.query)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe(data => {
        this.loading.set(LoadingState.LOADED);
        this.results.set(data.articles);

        // Used from http://www.jstips.co/en/create-range-0...n-easily-using-one-line/
        this.totalPages.set(
          Array.from(new Array(Math.ceil(data.articlesCount / this.limit)), (val, index) => index + 1),
        );
      });
  }
}
